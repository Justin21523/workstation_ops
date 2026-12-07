from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
import subprocess
import tempfile
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings, resolve_project_storage_root
from h3_studio.db.models import AssemblyRun, CandidateSpeechWindow, Clip, Episode, EpisodePromptSetting
from h3_studio.domain.enums import SceneTransitionMode, WorkflowMode
from h3_studio.production.latent_trim import read_latent_video_frames

AssemblyKind = Literal["VALIDATION", "PREVIEW", "MASTER"]

ASSEMBLY_PROFILE: dict[str, Any] = {
    "width": 736,
    "height": 416,
    "fps": 24,
    "video_codec": "h264",
    "container": "mp4",
    "pixel_format": "yuv420p",
    "audio_codec": "aac",
    "sample_rate": 48000,
    "channels": 2,
    "channel_layout": "stereo",
    "loudness_policy": {
        "method": "WHOLE_EPISODE_LOUDNORM_SINGLE_PASS",
        "integrated_lufs_target": -16.0,
        "true_peak_db": -1.5,
        "lra": 11.0,
        "per_clip_normalization": False,
    },
}


class EpisodeAssemblyError(ValueError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _probe(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise EpisodeAssemblyError(f"ffprobe failed for {path.name}: {result.stderr.strip()[:300]}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise EpisodeAssemblyError(f"ffprobe returned invalid JSON for {path.name}") from exc
    if not isinstance(payload, dict):
        raise EpisodeAssemblyError(f"ffprobe returned invalid payload for {path.name}")
    return payload


def _filter_events(path: Path, filter_name: str, options: str) -> list[str]:
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(path),
            "-vf" if filter_name != "silencedetect" else "-af",
            f"{filter_name}={options}",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        return [f"{filter_name} failed: {result.stderr.strip()[:180]}"]
    lines = result.stderr.splitlines()
    return [
        line.strip()
        for line in lines
        if filter_name in line and ("_start" in line or "_end" in line or "freeze_" in line)
    ]


def _stream_value(stream: dict[str, Any], key: str) -> str | None:
    value = stream.get(key)
    return str(value) if value is not None else None


def _mean_volume_db(path: Path, *, start_sec: float | None = None, duration_sec: float | None = None) -> float | None:
    command = ["ffmpeg", "-hide_banner"]
    if start_sec is not None:
        command.extend(["-ss", f"{max(start_sec, 0.0):.3f}"])
    command.extend(["-i", str(path)])
    if duration_sec is not None:
        command.extend(["-t", f"{max(duration_sec, 0.01):.3f}"])
    command.extend(["-af", "volumedetect", "-f", "null", "-"])
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        return None
    match = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", result.stderr)
    return float(match.group(1)) if match else None


def _voice_signature(clip: Clip, candidate: Any) -> dict[str, Any]:
    spec = candidate.clip_spec_json or {}
    bindings = spec.get("bindings", []) if isinstance(spec, dict) else []
    turns = spec.get("dialogue_turns", []) if isinstance(spec, dict) else []
    active = {
        str(turn.get("speaker_key"))
        for turn in turns
        if isinstance(turn, dict) and turn.get("speaker_key")
    }
    mapping = {
        str(binding.get("speaker_key")): {
            "character": binding.get("character_label"),
            "audio_slot": binding.get("audio_slot_index"),
        }
        for binding in bindings
        if isinstance(binding, dict) and binding.get("speaker_key") in active
    }
    return {"clip_index": clip.clip_index, "active_speakers": sorted(active), "mapping": mapping}


def validate_episode(
    session: Session,
    episode: Episode,
    settings: AppSettings,
    *,
    selected_clips: Sequence[Clip] | None = None,
    allow_incomplete_speaker_boundaries: bool = False,
) -> dict[str, Any]:
    """Validate an ordered canonical sequence without changing its state.

    ``selected_clips`` is intentionally read-only and exists for validation
    assembly of a prefix while a later Candidate is still under review.  The
    normal API path omits it and retains the full-episode behavior.
    """
    clips = sorted(
        tuple(selected_clips) if selected_clips is not None else tuple(episode.clips),
        key=lambda item: item.clip_index,
    )
    # T2-H0B: verify against the SAME project-aware canonical roots the
    # real promotion path resolved to -- otherwise a properly-isolated
    # Project's own canonical artifacts (nested under its storage
    # namespace) would spuriously fail this "is it under the canonical
    # root" check.
    project_settings = episode.project.settings_json if episode.project is not None else None
    canonical_video_root = resolve_project_storage_root(
        settings, project_settings,
        key="canonical_video_root", default=settings.resolved_canonical_video_root,
    )
    canonical_latent_root = resolve_project_storage_root(
        settings, project_settings,
        key="canonical_latent_root", default=settings.resolved_canonical_latent_root,
    )
    failures: list[str] = []
    warnings: list[str] = []
    order = [clip.clip_index for clip in clips]
    if not clips:
        failures.append("episode has no clips")
    elif order != list(range(1, len(clips) + 1)):
        failures.append(f"clip order is not contiguous: {order}")
    media: list[dict[str, Any]] = []
    voices: list[dict[str, Any]] = []
    transitions: list[dict[str, Any]] = []
    setting = session.get(EpisodePromptSetting, episode.id) if session is not None else None
    for index, clip in enumerate(clips):
        candidate = clip.canonical_candidate
        if clip.status.value != "ACCEPTED" or candidate is None:
            failures.append(f"clip {clip.clip_index} is not canonicalized")
            continue
        video_path = (
            Path(candidate.canonical_video_path).resolve()
            if candidate.canonical_video_path
            else None
        )
        latent_path = (
            Path(candidate.canonical_latent_path).resolve()
            if candidate.canonical_latent_path
            else None
        )
        if (
            video_path is None
            or not video_path.is_relative_to(canonical_video_root)
            or not video_path.is_file()
        ):
            failures.append(f"clip {clip.clip_index} canonical video is missing")
            continue
        if (
            latent_path is None
            or not latent_path.is_relative_to(canonical_latent_root)
            or not latent_path.is_file()
        ):
            failures.append(f"clip {clip.clip_index} canonical latent is missing")
        if clip.clip_index == 1:
            if clip.previous_canonical_clip_id is not None:
                failures.append("clip 1 has an unexpected previous canonical link")
        elif clip.previous_canonical_clip_id != clips[index - 1].id:
            failures.append(f"clip {clip.clip_index} previous canonical link is invalid")
        metadata = (candidate.workflow_snapshot_json or {}).get("metadata", {})
        if not isinstance(metadata, dict):
            metadata = {}

        workflow_mode_val: str | None = None
        workflow_profile = getattr(candidate, "workflow_profile", None)
        if workflow_profile is not None and getattr(workflow_profile, "mode", None) is not None:
            workflow_mode_val = (
                workflow_profile.mode.value
                if hasattr(workflow_profile.mode, "value")
                else str(workflow_profile.mode)
            )
        if not workflow_mode_val:
            workflow_mode_val = str(metadata.get("workflow_mode") or "") or None

        transition_mode_val = metadata.get("scene_transition_mode")
        if not transition_mode_val:
            contract_snap = getattr(candidate, "production_contract_snapshot_json", None) or {}
            if isinstance(contract_snap, dict):
                story_auth = contract_snap.get("story_authority") or {}
                if isinstance(story_auth, dict):
                    transition_mode_val = (
                        story_auth.get("scene_transition_authority")
                        or story_auth.get("scene_transition_mode")
                    )
        if transition_mode_val is not None:
            if hasattr(transition_mode_val, "value"):
                transition_mode_val = str(transition_mode_val.value)
            else:
                transition_mode_val = str(transition_mode_val)

        prev_clip_idx = metadata.get("previous_clip_index")
        if clip.clip_index == 1:
            if prev_clip_idx is not None:
                failures.append("clip 1 workflow latent LOAD index is invalid")
        else:
            if not workflow_mode_val:
                failures.append(
                    f"clip {clip.clip_index} workflow mode metadata is missing"
                )
            elif workflow_mode_val == WorkflowMode.START.value:
                if transition_mode_val == SceneTransitionMode.NEW_SCENE_REESTABLISH.value:
                    if prev_clip_idx is not None:
                        failures.append(
                            f"clip {clip.clip_index} new scene re-establish must not load a previous latent"
                        )
                else:
                    failures.append(
                        f"clip {clip.clip_index} START workflow requires NEW_SCENE_REESTABLISH"
                    )
            elif workflow_mode_val == WorkflowMode.CONTINUE.value:
                if transition_mode_val == SceneTransitionMode.NEW_SCENE_REESTABLISH.value:
                    failures.append(
                        f"clip {clip.clip_index} CONTINUE workflow is incompatible with NEW_SCENE_REESTABLISH"
                    )
                elif prev_clip_idx != clip.clip_index - 1:
                    failures.append(
                        f"clip {clip.clip_index} workflow latent LOAD index is invalid"
                    )
            else:
                failures.append(
                    f"clip {clip.clip_index} workflow mode metadata is missing"
                )
        spec = candidate.clip_spec_json or {}
        shot_intent = spec.get("shot_intent") if isinstance(spec, dict) else None
        if isinstance(shot_intent, dict):
            transition_in = str(shot_intent.get("transition_in") or "CONTINUOUS")
            transition_out = str(shot_intent.get("transition_out") or "CONTINUOUS")
            transitions.append({
                "clip_index": clip.clip_index,
                "transition_in": transition_in,
                "transition_out": transition_out,
                "assembly_semantics": "CONCAT_PRESERVE" if transition_in in {
                    "CONTINUOUS", "CUT", "REACTION_CUT", "MATCH_CUT"
                } and transition_out in {
                    "CONTINUOUS", "CUT", "REACTION_CUT", "MATCH_CUT"
                } else "UNSUPPORTED",
            })
            unsupported = (
                []
                if (setting is not None and setting.prompt_compiler == "v3")
                else [
                    value for value in (transition_in, transition_out)
                    if value in {"DISSOLVE", "AUDIO_CROSSFADE"}
                ]
            )
            if unsupported:
                warnings.append(
                    f"clip {clip.clip_index} explicit transition unsupported by safe concat: "
                    + ", ".join(sorted(set(unsupported)))
                )
                failures.append(
                    f"UNSUPPORTED_EXPLICIT_TRANSITION clip {clip.clip_index}: "
                    + ", ".join(sorted(set(unsupported)))
                )
        expected_first = clip.expected_first_speaker or spec.get("first_speaker")
        expected_last = clip.expected_last_speaker or spec.get("last_speaker")
        if (
            not expected_first
            or not expected_last
            or not clip.actual_first_speaker
            or not clip.actual_last_speaker
        ):
            active_speakers = {
                str(turn.get("speaker_key"))
                for turn in (spec.get("dialogue_turns", []) if isinstance(spec, dict) else [])
                if isinstance(turn, dict) and turn.get("speaker_key")
            }
            if active_speakers:
                message = f"clip {clip.clip_index} speaker boundary is incomplete"
                if allow_incomplete_speaker_boundaries:
                    warnings.append(message + "; legacy accepted artifact, human review required")
                else:
                    failures.append(message)
            else:
                warnings.append(
                    f"clip {clip.clip_index} has no active speaker boundary; silent/non-dialogue boundary"
                )
        elif (
            expected_first != clip.actual_first_speaker or expected_last != clip.actual_last_speaker
        ):
            failures.append(f"clip {clip.clip_index} actual speaker boundary differs from expected")
        signature = _voice_signature(clip, candidate)
        if signature["active_speakers"] and not signature["mapping"]:
            failures.append(f"clip {clip.clip_index} has active dialogue without voice mapping")
        voices.append(signature)
        try:
            probe = _probe(video_path)
        except EpisodeAssemblyError as exc:
            failures.append(str(exc))
            continue
        streams = probe.get("streams", [])
        video = next((item for item in streams if item.get("codec_type") == "video"), None)
        audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
        if not isinstance(video, dict) or not isinstance(audio, dict):
            failures.append(f"clip {clip.clip_index} must contain video and audio streams")
            continue
        duration = float(probe.get("format", {}).get("duration", 0) or 0)
        if not math.isfinite(duration) or duration <= 0:
            failures.append(f"clip {clip.clip_index} has invalid duration")
        media_item = {
            "clip_index": clip.clip_index,
            "path": candidate.canonical_video_path,
            "sha256": _sha256(video_path),
            "duration_sec": duration,
            "width": video.get("width"),
            "height": video.get("height"),
            "fps": video.get("r_frame_rate"),
            "video_codec": video.get("codec_name"),
            "audio_codec": audio.get("codec_name"),
            "sample_rate": audio.get("sample_rate"),
            "black_events": _filter_events(video_path, "blackdetect", "d=0.25:pix_th=0.10"),
            "freeze_events": _filter_events(video_path, "freezedetect", "n=-60dB:d=0.5"),
            # Short leading/trailing silence and dialogue pauses are normal in
            # generated speech. Treat only a sustained >=0.8s silence as an
            # assembly-blocking gap; retain the raw detector output for audit.
            "audio_gap_events": _filter_events(video_path, "silencedetect", "noise=-45dB:d=0.8"),
            "audio_mean_volume_db": _mean_volume_db(video_path),
        }
        is_v3_empty_plate = bool(
            setting is not None
            and setting.prompt_compiler == "v3"
            and (
                ((candidate.qc_review_json or {}).get("v31") or {}).get("empty_plate")
                or (workflow_profile is not None and workflow_profile.key == "h3_empty_fl2va_i2v")
                or metadata.get("workflow_profile_key") == "h3_empty_fl2va_i2v"
            )
        )
        if media_item["black_events"]:
            failures.append(f"clip {clip.clip_index} has black events")
        if media_item["freeze_events"]:
            if is_v3_empty_plate:
                warnings.append(f"clip {clip.clip_index} empty_plate has static-frame freeze events (exempted)")
            else:
                failures.append(f"clip {clip.clip_index} has freeze events")
        # A multi-turn dialogue intentionally contains a short silent handoff.
        # Keep the raw silencedetect evidence in the report, but do not reject a
        # clip solely because that planned handoff is audible as silence.
        if media_item["audio_gap_events"]:
            turns = spec.get("dialogue_turns", []) if isinstance(spec, dict) else []
            if isinstance(turns, list) and len(turns) > 1:
                warnings.append(f"clip {clip.clip_index} contains planned dialogue handoff silence")
            else:
                warnings.append(
                    f"clip {clip.clip_index} contains sustained silence proxy events; "
                    "silence is retained for human/audio review"
                )
        if setting is not None and setting.prompt_compiler == "v3":
            window = session.get(CandidateSpeechWindow, candidate.id)
            if window is not None:
                duration = float(media_item["duration_sec"])
                start = max(window.speech_in - settings.assembly_speech_pre_sec, 0.0)
                end = min(window.speech_out + settings.assembly_speech_post_sec, duration)
                media_item["trim"] = {"start_sec": round(start, 3), "end_sec": round(end, 3),
                                      "removed_head_sec": round(start, 3), "removed_tail_sec": round(duration - end, 3)}
                turns = (candidate.clip_spec_json or {}).get("dialogue_turns") or []
                if turns:
                    media_item["speech"] = {"in": window.speech_in, "out": window.speech_out,
                                            "words": [[w["start"], w["end"]] for w in window.words_json or []],
                                            "first": turns[0].get("speaker_key"), "last": turns[-1].get("speaker_key")}
            elif (candidate.clip_spec_json or {}).get("dialogue_turns"):
                warnings.append(f"clip {clip.clip_index} has no measured speech window; used untrimmed")
        if setting is not None and setting.prompt_compiler == "v3":
            media_item["level_clips"] = True
            media_item["candidate_id"] = str(candidate.id)
            out_meta = candidate.output_metadata_json or {}
            if isinstance(out_meta, dict) and isinstance(out_meta.get("trim_metadata"), dict):
                media_item["trim_metadata"] = out_meta["trim_metadata"]
            if candidate.canonical_latent_path or candidate.latent_path:
                media_item["canonical_latent_path"] = candidate.canonical_latent_path or candidate.latent_path
            if candidate.video_context is not None:
                media_item["video_context"] = int(candidate.video_context)
            cont = ((candidate.workflow_snapshot_json or {}).get("metadata") or {}).get("continuity_contract") or {}
            media_item["workflow_mode"] = workflow_mode_val or ((candidate.workflow_snapshot_json or {}).get("metadata") or {}).get("workflow_mode")
            media_item["scene_transition_mode"] = transition_mode_val
            plan_snap = getattr(clip, "planning_snapshot_json", None) or {}
            raw_tstyle = (
                (spec.get("transition_style") if isinstance(spec, dict) else None)
                or (shot_intent.get("transition_in") if isinstance(shot_intent, dict) else None)
                or (plan_snap.get("transition_style") if isinstance(plan_snap, dict) else None)
            )
            media_item["transition_style"] = _normalize_transition_style(raw_tstyle)
            trim_cont = cont.get("trim_continuation") if isinstance(cont, dict) else None
            if isinstance(trim_cont, dict) and trim_cont.get("active"):
                media_item["trim_continuation"] = trim_cont
        media.append(media_item)
    if setting is not None and setting.prompt_compiler == "v3":
        _apply_trim_aware_joins(media)
    if any("speech" in item for item in media):  # only Episodes with the compiler switch have measured speech
        _tighten_speaker_changes(media, settings.assembly_turn_gap_sec)
    if setting is not None and setting.prompt_compiler == "v3":
        _apply_cross_scene_breathing(media)
    for previous, current in itertools.pairwise(voices):
        if (
            previous["mapping"]
            and current["mapping"]
            and set(previous["mapping"]) != set(current["mapping"])
        ):
            warnings.append(f"speaker set changes at clip {current['clip_index']}: review handoff")
        for speaker_key in set(previous["mapping"]).intersection(current["mapping"]):
            if (
                previous["mapping"][speaker_key]["audio_slot"]
                != current["mapping"][speaker_key]["audio_slot"]
            ):
                failures.append(
                    f"speaker {speaker_key} changes audio slot at clip {current['clip_index']}"
                )
    boundary_qc: list[dict[str, Any]] = []
    for previous, current in itertools.pairwise(media):
        previous_path = Path(previous["path"])
        current_path = Path(current["path"])
        previous_tail = _mean_volume_db(
            previous_path,
            start_sec=max(float(previous["duration_sec"]) - 0.5, 0.0),
            duration_sec=0.5,
        )
        current_head = _mean_volume_db(current_path, duration_sec=0.5)
        delta = (
            round(abs(previous_tail - current_head), 3)
            if previous_tail is not None and current_head is not None
            else None
        )
        evidence = {
            "from_clip": previous["clip_index"],
            "to_clip": current["clip_index"],
            "previous_tail_mean_db": previous_tail,
            "current_head_mean_db": current_head,
            "delta_db": delta,
            "evidence_type": "LOUDNESS_PROXY_NOT_ARTISTIC_VERIFICATION",
        }
        boundary_qc.append(evidence)
        if delta is not None and delta > 12.0:
            warnings.append(
                f"audio boundary level jump proxy >12dB between clips "
                f"{previous['clip_index']} and {current['clip_index']}"
            )
    return {
        "passed": not failures,
        "critical_failures": failures,
        "warnings": warnings,
        "clip_order": order,
        "media": media,
        "voice_continuity": voices,
        "transitions": transitions,
        "audio_boundary_qc": boundary_qc,
        "assembly_profile": ASSEMBLY_PROFILE,
        "speaker_handoff": [
            {
                "from_clip": a.clip_index,
                "from_last": a.actual_last_speaker,
                "to_clip": b.clip_index,
                "to_first": b.actual_first_speaker,
            }
            for a, b in itertools.pairwise(clips)
        ],
    }


CLIP_TARGET_LUFS = -18.0
CROSSFADE_SEC = 0.04
CROSS_SAMPLES = round(CROSSFADE_SEC * 48000)
CROSS_SCENE_TAIL_MIN_SEC = 0.45
CROSS_SCENE_TAIL_TARGET_SEC = 0.55
CROSS_SCENE_HEAD_MIN_SEC = 0.65
CROSS_SCENE_HEAD_TARGET_SEC = 0.80
CROSS_SCENE_HEAD_MAX_SEC = 0.90
FADE_BLACK_OUT_FRAMES = 8      # 0.333s (~0.35s) fade out to black
FADE_BLACK_PAUSE_FRAMES = 4    # 0.167s (~0.15s) black hold pause
FADE_BLACK_IN_FRAMES = 8       # 0.333s (~0.35s) fade in from black
DISSOLVE_FRAMES = 8            # 0.333s (~0.35s) soft video/audio dissolve
CINEMATIC_TRANSITIONS = ("hard_cut", "fade_black", "dissolve")


def _normalize_transition_style(raw: Any) -> str | None:
    if not raw:
        return None
    val = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
    if val in ("fade_black", "fade_to_black", "fade"):
        return "fade_black"
    if val in ("dissolve", "cross_dissolve", "crossfade"):
        return "dissolve"
    if val in ("hard_cut", "cut"):
        return "hard_cut"
    return None


def _is_cross_scene_item(item: dict[str, Any]) -> bool:
    if item.get("scene_transition_mode") == SceneTransitionMode.NEW_SCENE_REESTABLISH.value:
        return True
    return str(item.get("workflow_mode") or "").upper() == WorkflowMode.START.value


def _apply_cross_scene_breathing(media: list[dict[str, Any]]) -> None:
    """Enforce lingering tails (>=0.45-0.60s), full entry visual buffer (>=0.65-0.90s), and cross-scene transition style."""
    if media and media[0].get("speech") and not media[0].get("trim_locked_start"):
        if media[0].get("scene_transition_mode") == SceneTransitionMode.NEW_SCENE_REESTABLISH.value or media[0].get("transition_style") is not None:
            sp_in = float(media[0]["speech"]["in"])
            trim0 = media[0].setdefault("trim", {"start_sec": 0.0, "end_sec": round(float(media[0]["duration_sec"]), 3), "removed_head_sec": 0.0, "removed_tail_sec": 0.0})
            entry0 = 0.0 if sp_in <= CROSS_SCENE_HEAD_MAX_SEC else round(max(0.0, sp_in - CROSS_SCENE_HEAD_TARGET_SEC), 3)
            trim0["start_sec"] = entry0
            trim0["removed_head_sec"] = entry0
            media[0]["trim_locked_start"] = True
            media[0]["cross_scene_entry_buffer_sec"] = round(sp_in - entry0, 3)

    for previous, current in itertools.pairwise(media):
        if not _is_cross_scene_item(current):
            continue
        style = _normalize_transition_style(current.get("transition_style")) or "fade_black"
        current["transition_from_prev"] = style
        previous["transition_to_next"] = style

        prev_dur = float(previous["duration_sec"])
        prev_trim = previous.setdefault(
            "trim",
            {"start_sec": 0.0, "end_sec": round(prev_dur, 3), "removed_head_sec": 0.0, "removed_tail_sec": 0.0},
        )
        if previous.get("speech") and not previous.get("trim_locked_end"):
            sp_out = float(previous["speech"]["out"])
            linger_end = round(min(max(sp_out + CROSS_SCENE_TAIL_MIN_SEC, sp_out + CROSS_SCENE_TAIL_TARGET_SEC), prev_dur), 3)
            prev_trim["end_sec"] = round(max(float(prev_trim.get("end_sec") or 0.0), linger_end), 3)
            prev_trim["removed_tail_sec"] = round(max(0.0, prev_dur - prev_trim["end_sec"]), 3)
            previous["trim_locked_end"] = True
            previous["cross_scene_tail_linger_sec"] = round(prev_trim["end_sec"] - sp_out, 3)

        curr_dur = float(current["duration_sec"])
        curr_trim = current.setdefault(
            "trim",
            {"start_sec": 0.0, "end_sec": round(curr_dur, 3), "removed_head_sec": 0.0, "removed_tail_sec": 0.0},
        )
        if current.get("speech") and not current.get("trim_locked_start"):
            sp_in = float(current["speech"]["in"])
            entry_start = 0.0 if sp_in <= CROSS_SCENE_HEAD_MAX_SEC else round(max(0.0, sp_in - CROSS_SCENE_HEAD_TARGET_SEC), 3)
            curr_trim["start_sec"] = entry_start
            curr_trim["removed_head_sec"] = entry_start
            current["trim_locked_start"] = True
            current["cross_scene_entry_buffer_sec"] = round(sp_in - entry_start, 3)


def _integrated_lufs(path: Path) -> float | None:
    done = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                          capture_output=True, text=True, timeout=300, check=False)
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", done.stderr)
    return float(found[-1]) if found and float(found[-1]) > -69.0 else None


def _resolve_trim_cut_mp4_frames(previous: dict[str, Any], tc: dict[str, Any]) -> int:
    """Resolve MP4-aligned trim end frame, preserving legacy fallback (latent_frames - raw_mp4_frames)."""
    if tc.get("trim_cut_mp4_frames") is not None:
        return max(1, int(tc["trim_cut_mp4_frames"]))
    prev_tm = previous.get("trim_metadata")
    if isinstance(prev_tm, dict) and prev_tm.get("trim_cut_mp4_frames") is not None:
        return max(1, int(prev_tm["trim_cut_mp4_frames"]))
    f_cut_latent = int(tc["trim_cut_frames"])
    prev_path = Path(str(previous["path"])) if previous.get("path") else None
    raw_mp4_frames = _exact_video_frames(_probe(prev_path)) if prev_path is not None and prev_path.is_file() else None
    latent_src = tc.get("canonical_latent_path") or previous.get("canonical_latent_path")
    latent_frames = read_latent_video_frames(Path(str(latent_src))) if latent_src else None
    if latent_frames is not None and raw_mp4_frames is not None and (latent_frames - raw_mp4_frames) > 0:
        offset = latent_frames - raw_mp4_frames
    elif tc.get("source_context_frames") is not None:
        offset = int(tc["source_context_frames"])
    elif previous.get("video_context") is not None and str(previous.get("workflow_mode") or "").upper() != "START":
        offset = int(previous["video_context"])
    else:
        offset = 0
    return max(1, f_cut_latent - max(0, offset))


def _apply_trim_aware_joins(media: list[dict[str, Any]]) -> None:
    """Fix export join points to trim_cut_mp4_frames / 24.0 -> 0.0 whenever next Clip consumed a trimmed latent."""
    for previous, current in itertools.pairwise(media):
        tc = current.get("trim_continuation")
        if not (isinstance(tc, dict) and tc.get("active") and (tc.get("trim_cut_mp4_frames") or tc.get("trim_cut_frames"))):
            continue
        if tc.get("source_candidate_id") and tc.get("source_candidate_id") != previous.get("candidate_id"):
            continue
        f_cut_mp4 = _resolve_trim_cut_mp4_frames(previous, tc)
        prev_dur = float(previous["duration_sec"])
        cut_sec = round(min(f_cut_mp4 / 24.0, prev_dur), 6)
        prev_trim = previous.setdefault(
            "trim",
            {"start_sec": 0.0, "end_sec": round(prev_dur, 3), "removed_head_sec": 0.0, "removed_tail_sec": 0.0},
        )
        prev_trim["end_sec"] = cut_sec
        prev_trim["trim_cut_mp4_frames"] = f_cut_mp4
        prev_trim["removed_tail_sec"] = round(max(0.0, prev_dur - cut_sec), 6)
        previous["trim_locked_end"] = True
        curr_dur = float(current["duration_sec"])
        curr_trim = current.setdefault(
            "trim",
            {"start_sec": 0.0, "end_sec": round(curr_dur, 3), "removed_head_sec": 0.0, "removed_tail_sec": 0.0},
        )
        curr_trim["start_sec"] = 0.0
        curr_trim["removed_head_sec"] = 0.0
        current["trim_locked_start"] = True


def _tighten_speaker_changes(media: list[dict[str, Any]], gap: float) -> None:
    """Where the speaker changes within a scene, keep ``gap`` seconds between the last word and the next first word."""
    before = round(gap / 3, 3)
    for previous, current in itertools.pairwise(media):
        if _is_cross_scene_item(current):
            continue
        a, b = previous.get("speech"), current.get("speech")
        if not a or not b or a["last"] == b["first"]:
            continue
        trim, duration = previous["trim"], float(previous["duration_sec"])
        if not previous.get("trim_locked_end"):
            trim["end_sec"] = round(min(a["out"] + gap - before, duration), 3)
            trim["removed_tail_sec"] = round(duration - trim["end_sec"], 3)
        if not current.get("trim_locked_start"):
            current["trim"]["start_sec"] = current["trim"]["removed_head_sec"] = round(max(b["in"] - before, 0.0), 3)


def _speech_lufs(path: Path, words: list[list[float]]) -> float | None:
    """Loudness of the spoken parts only (room sound between and around the words is left out)."""
    spans: list[list[float]] = []
    for start, end in words:
        if spans and start - spans[-1][1] <= 0.2:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    total = sum(end - start for start, end in spans)
    if total <= 0.05:
        return None
    n = len(spans)
    chains = [f"[0:a]aresample=48000,asplit={n}" + "".join(f"[s{i}]" for i in range(n))]
    chains += [f"[s{i}]atrim={start:.3f}:{end:.3f},asetpts=PTS-STARTPTS[t{i}]" for i, (start, end) in enumerate(spans)]
    # short replies are repeated up to 2 s so the 400 ms measurement blocks are filled with speech
    chains.append("".join(f"[t{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1,aloop=loop=-1:size={int(total * 48000)},"
                  f"atrim=0:{max(total, 2.0):.3f},ebur128=framelog=quiet[out]")
    done = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-filter_complex", ";".join(chains), "-map", "[out]", "-f", "null", "-"],
                          capture_output=True, text=True, timeout=300, check=False)
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", done.stderr)
    return float(found[-1]) if found and float(found[-1]) > -69.0 else None


def _exact_video_frames(probe: dict[str, Any]) -> int:
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    nb = video.get("nb_frames")
    if nb is not None and str(nb).isdigit() and int(nb) > 0:
        return int(nb)
    dur = float(video.get("duration") or probe.get("format", {}).get("duration") or 0.0)
    return max(1, round(dur * 24))


def _stream_fps(video: dict[str, Any]) -> float:
    raw = str(video.get("r_frame_rate") or "24/1")
    if "/" in raw:
        num, den = raw.split("/", 1)
        return float(num) / max(float(den), 1.0)
    return float(raw)


def _snap_trim_frames(item: dict[str, Any]) -> tuple[int, int] | None:
    trim = item.get("trim")
    if not isinstance(trim, dict):
        return None
    probe = _probe(Path(item["path"]))
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    fps = _stream_fps(video)
    if abs(fps - 24.0) < 0.01 and video.get("nb_frames") and str(video["nb_frames"]).isdigit():
        src_frames = int(video["nb_frames"])
    else:
        src_dur = float(video.get("duration") or probe.get("format", {}).get("duration") or item.get("duration_sec") or 0.0)
        src_frames = max(1, round(src_dur * 24))
    start_sec = float(trim.get("start_sec") or 0.0)
    end_sec = float(trim.get("end_sec") or (src_frames / 24.0))
    sf = round(start_sec * 24) if item.get("trim_locked_start") else max(0, math.floor(start_sec * 24))
    ef = round(end_sec * 24) if item.get("trim_locked_end") else max(sf + 1, math.ceil(end_sec * 24))
    sf = min(max(0, sf), max(0, src_frames - 1))
    ef = min(max(sf + 1, ef), src_frames)
    return sf, ef


def _build_concat_file(paths: list[Path], list_path: Path) -> None:
    with list_path.open("w", encoding="utf-8") as listing:
        for source_path in paths:
            source = source_path.as_posix().replace("'", "'\\''")
            listing.write(f"file '{source}'\n")


def _concat_video_lossless(paths: list[Path], out_path: Path, list_path: Path) -> None:
    _build_concat_file(paths, list_path)
    result = subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-f", "concat", "-safe", "0",
            "-i", str(list_path), "-map", "0:v:0", "-c:v", "copy",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        timeout=1800,
        check=False,
    )
    if result.returncode != 0:
        raise EpisodeAssemblyError(f"FFmpeg concat failed: {result.stderr.strip()[-500:]}")


def _xfade_video_dissolve(
    left_path: Path,
    left_frames: int,
    right_path: Path,
    dissolve_frames: int,
    out_path: Path,
    *,
    preset: str,
    crf: str,
) -> None:
    dur_sec = dissolve_frames / 24.0
    offset_sec = max(0, left_frames - dissolve_frames) / 24.0
    fc = (
        f"[0:v]settb=1/24,fps=24[v0];"
        f"[1:v]settb=1/24,fps=24[v1];"
        f"[v0][v1]xfade=transition=fade:duration={dur_sec:.8f}:offset={offset_sec:.8f},"
        f"fps=24,setpts=N/(24*TB),format=yuv420p[vo]"
    )
    result = subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-i", str(left_path), "-i", str(right_path),
            "-filter_complex", fc, "-map", "[vo]",
            "-c:v", "libx264", "-preset", preset, "-crf", crf,
            "-pix_fmt", "yuv420p", "-r", "24", "-video_track_timescale", "12288",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        timeout=1800,
        check=False,
    )
    if result.returncode != 0:
        raise EpisodeAssemblyError(f"FFmpeg dissolve xfade failed: {result.stderr.strip()[-500:]}")


def _level_and_crossfade(
    media: list[dict[str, Any]],
    parts: list[Path],
    joined: Path,
    output: Path,
    *,
    apply_limiter: bool = False,
    total_timeline_frames: int | None = None,
) -> None:
    """Bring each Clip to one loudness and crossfade/transition joins; audio lengths lock strictly to exact video frames.

    Every part but the last using a standard cut/crossfade is padded by CROSS_SAMPLES (1920 samples = 0.04s @ 48kHz),
    while fade_black inserts exact pause silence and dissolve overlaps exact D*2000 samples without padding.
    """
    command = ["ffmpeg", "-y", "-hide_banner", "-i", str(joined)]
    chains: list[str] = []
    cross_samples = CROSS_SAMPLES
    computed_frames = 0
    for number, (item, part) in enumerate(zip(media, parts, strict=True), 1):
        # sound comes from the source Clip so the overlap is real room sound rather than silence
        command += ["-vn", "-i", str(item["path"])]
        snapped = item.get("trim_snapped") if isinstance(item.get("trim_snapped"), dict) else None
        start = float((snapped or item.get("trim") or {}).get("start_sec") or 0.0)
        loudness = _speech_lufs(Path(item["path"]), item["speech"]["words"]) if item.get("speech") else None
        if loudness is None:
            loudness = _integrated_lufs(Path(item["path"])) if item.get("exact_frames") else _integrated_lufs(part)
        gain = 0.0 if loudness is None else max(-18.0, min(18.0, CLIP_TARGET_LUFS - loudness))
        item["leveling"] = {"input_lufs": loudness, "gain_db": round(gain, 2), "gated": "speech" if item.get("speech") else "whole"}
        if item.get("exact_frames"):
            nf = int(item["exact_frames"])
            start_frame = int((snapped or {}).get("start_frame") or round(start * 24))
            start_sample = max(0, start_frame * 2000)
            base_samples = nf * 2000
            computed_frames += nf
        else:
            part_probe = _probe(part)
            v_st = next((s for s in part_probe.get("streams", []) if s.get("codec_type") == "video"), {})
            if v_st.get("nb_frames") and str(v_st["nb_frames"]).isdigit():
                fps = _stream_fps(v_st)
                nf = int(v_st["nb_frames"])
                base_samples = round((nf / max(fps, 1.0)) * 48000)
                computed_frames += nf
            else:
                dur_p = float(part_probe["format"]["duration"])
                base_samples = round(dur_p * 48000)
                computed_frames += round(dur_p * 24)
            start_sample = max(0, round(start * 48000))

        next_trans = media[number].get("transition_from_prev") if number < len(media) else None
        pad_samples = cross_samples if (number < len(parts) and next_trans not in ("fade_black", "dissolve")) else 0
        keep_samples = base_samples + pad_samples
        filters = [
            f"[{number}:a]aresample=48000:async=1:first_pts=0",
            "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo",
            "apad",
            f"atrim=start_sample={start_sample}:end_sample={start_sample + keep_samples}",
            "asetpts=PTS-STARTPTS",
            f"volume={gain:.2f}dB",
        ]
        if item.get("transition_from_prev") == "fade_black":
            fi_n = int(item.get("fade_in_frames") or FADE_BLACK_IN_FRAMES)
            filters.append(f"afade=t=in:st=0:d={fi_n / 24.0:.6f}")
        if next_trans == "fade_black":
            fo_n = int(item.get("fade_out_frames") or FADE_BLACK_OUT_FRAMES)
            fo_sec = fo_n / 24.0
            st_sec = max(0.0, base_samples / 48000.0 - fo_sec)
            filters.append(f"afade=t=out:st={st_sec:.6f}:d={fo_sec:.6f}")
        chains.append(",".join(filters) + f"[a{number}]")

    last = "a1"
    for number in range(2, len(parts) + 1):
        curr_item = media[number - 1]
        trans = curr_item.get("transition_from_prev")
        if trans == "fade_black":
            pause_frames = int(curr_item.get("fade_black_pause_frames") or FADE_BLACK_PAUSE_FRAMES)
            pause_samples = pause_frames * 2000
            chains.append(
                f"aevalsrc=0:channel_layout=stereo:sample_rate=48000:d={max(0.5, pause_samples / 48000.0 + 0.1):.3f},"
                f"atrim=end_sample={pause_samples},asetpts=PTS-STARTPTS[sp{number}]"
            )
            chains.append(f"[{last}][sp{number}][a{number}]concat=n=3:v=0:a=1[x{number}]")
        elif trans == "dissolve":
            d_samples = int(curr_item.get("dissolve_overlap_frames") or DISSOLVE_FRAMES) * 2000
            chains.append(f"[{last}][a{number}]acrossfade=ns={d_samples}:c1=qsin:c2=qsin[x{number}]")
        else:
            chains.append(f"[{last}][a{number}]acrossfade=ns={cross_samples}:c1=qsin:c2=qsin[x{number}]")
        last = f"x{number}"

    final_chain = f"[{last}]"
    tail_filters: list[str] = []
    if apply_limiter:
        tail_filters.append("alimiter=limit=0.84:level=disabled")
    if total_timeline_frames is not None and total_timeline_frames > 0:
        tail_filters.extend(["apad", f"atrim=end_sample={int(total_timeline_frames) * 2000}", "asetpts=PTS-STARTPTS"])
    if tail_filters:
        chains.append(final_chain + ",".join(tail_filters) + "[aout]")
        audio_out = "[aout]"
    else:
        audio_out = final_chain
    fc_file = output.parent / f".fc_{uuid.uuid4().hex}.txt"
    fc_file.write_text(";".join(chains), encoding="utf-8")
    try:
        command += [
            "-filter_complex_script", str(fc_file),
            "-map", "0:v:0", "-map", audio_out,
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", str(output),
        ]
        done = subprocess.run(command, capture_output=True, text=True, timeout=1800, check=False)
        if done.returncode != 0:
            raise EpisodeAssemblyError(f"FFmpeg leveling failed: {done.stderr.strip()[-500:]}")
    finally:
        fc_file.unlink(missing_ok=True)


def export_validation_sequence(
    session: Session,
    episode: Episode,
    settings: AppSettings,
    *,
    selected_clips: Sequence[Clip],
) -> dict[str, Any]:
    """Export a non-canonical, reviewable assembly from approved Clips.

    This deliberately does not create an ``AssemblyRun`` or commit anything.
    The caller receives provenance and can archive the artifact as evidence;
    publishing remains the existing explicit PREVIEW/MASTER operation.
    """
    clips = tuple(sorted(selected_clips, key=lambda item: item.clip_index))
    report = validate_episode(
        session,
        episode,
        settings,
        selected_clips=clips,
        allow_incomplete_speaker_boundaries=True,
    )
    result: dict[str, Any] = {
        "validation_purpose": "F15-E_REAL_APPROVED_CANONICAL_SEQUENCE",
        "canonical_publish": False,
        "clip_indices": [clip.clip_index for clip in clips],
        "speaker_boundary_policy": (
            "INCOMPLETE_LEGACY_BOUNDARIES_WARN_ONLY_HUMAN_REVIEW_REQUIRED"
        ),
        "report": report,
    }
    if not report["passed"]:
        return result
    export_id = uuid.uuid4()
    output, metadata = _export(settings, episode, report, "PREVIEW", export_id)
    manifest = {
        "schema_version": 1,
        "validation_export_id": str(export_id),
        "episode_id": str(episode.id),
        "validation_purpose": result["validation_purpose"],
        "canonical_publish": False,
        "source_snapshot": {
            "clips": [
                {"clip_index": item["clip_index"], "sha256": item["sha256"]}
                for item in report["media"]
            ]
        },
        "qc_report": report,
        "output": metadata,
        "generated_at": datetime.now(UTC).isoformat(),
    }
    manifest_path = output.parent / "validation_assembly_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    result["output"] = {**metadata, "manifest_path": str(manifest_path)}
    return result


def _export(
    settings: AppSettings,
    episode: Episode,
    report: dict[str, Any],
    kind: AssemblyKind,
    run_id: uuid.UUID,
) -> tuple[Path, dict[str, Any]]:
    output_dir = (
        settings.resolved_episode_export_root
        / f"episode_{episode.episode_number:04d}"
        / str(run_id)
    )
    output_dir.mkdir(parents=True, exist_ok=False)
    output = output_dir / ("preview.mp4" if kind == "PREVIEW" else "master.mp4")
    crf = "28" if kind == "PREVIEW" else "18"
    preset = "veryfast" if kind == "PREVIEW" else "medium"
    leveled = bool(report["media"]) and all(item.get("level_clips") for item in report["media"])
    with tempfile.TemporaryDirectory(prefix="h3-assembly-") as temp_name:
        temp_dir = Path(temp_name)
        normalized_paths: list[Path] = []
        total_exact_frames = 0
        cinematic_active = leveled and any(
            m.get("transition_from_prev") in ("fade_black", "dissolve") for m in report["media"]
        )
        for index, item in enumerate(report["media"], 1):
            normalized = temp_dir / f"normalized_{index:04d}.mov"
            snapped_bounds = _snap_trim_frames(item)
            vf_parts = []
            if snapped_bounds is not None:
                sf, ef = snapped_bounds
                est_nf = ef - sf
                vf_parts.append(f"fps=24,trim=start_frame={sf}:end_frame={ef},setpts=N/(24*TB)")
            else:
                est_nf = _exact_video_frames(_probe(Path(item["path"])))
                vf_parts.append("fps=24,setpts=N/(24*TB)")
            vf_parts.append(
                "scale=736:416:force_original_aspect_ratio=decrease,pad=736:416:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
            )
            if cinematic_active and item.get("transition_from_prev") == "fade_black" and est_nf >= 6:
                fi_n = min(FADE_BLACK_IN_FRAMES, max(2, est_nf // 3))
                item["fade_in_frames"] = fi_n
                vf_parts.append(f"fade=t=in:s=0:n={fi_n}:color=black")
            if cinematic_active and item.get("transition_to_next") == "fade_black" and est_nf >= 6:
                fo_n = min(FADE_BLACK_OUT_FRAMES, max(2, est_nf // 3))
                item["fade_out_frames"] = fo_n
                vf_parts.append(f"fade=t=out:s={max(0, est_nf - fo_n)}:n={fo_n}:color=black")
            result = subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-i", str(Path(item["path"])),
                    "-map", "0:v:0", "-an",
                    "-vf", ",".join(vf_parts),
                    "-c:v", "libx264", "-preset", preset, "-crf", crf,
                    "-pix_fmt", "yuv420p", "-r", "24", "-video_track_timescale", "12288",
                    str(normalized),
                ],
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
            )
            if result.returncode != 0:
                raise EpisodeAssemblyError(
                    f"FFmpeg normalization failed for clip {item['clip_index']}: "
                    f"{result.stderr.strip()[-500:]}"
                )
            nf = _exact_video_frames(_probe(normalized))
            item["exact_frames"] = nf
            total_exact_frames += nf
            if snapped_bounds is not None:
                sf, _ = snapped_bounds
                item["trim_snapped"] = {
                    "start_frame": sf,
                    "end_frame": sf + nf,
                    "start_sec": round(sf / 24.0, 6),
                    "end_sec": round((sf + nf) / 24.0, 6),
                }
            normalized_paths.append(normalized)

        timeline_frames = total_exact_frames
        if cinematic_active:
            groups: list[dict[str, Any]] = [{"paths": [normalized_paths[0]], "frames": int(report["media"][0]["exact_frames"]), "join_trans": None, "join_item": None}]
            for idx in range(1, len(report["media"])):
                curr_item = report["media"][idx]
                trans = curr_item.get("transition_from_prev")
                part_path = normalized_paths[idx]
                part_frames = int(curr_item["exact_frames"])
                if trans == "fade_black":
                    pause_n = int(curr_item.get("fade_black_pause_frames") or FADE_BLACK_PAUSE_FRAMES)
                    curr_item["fade_black_pause_frames"] = pause_n
                    black_path = temp_dir / f"black_pause_{idx:04d}.mov"
                    subprocess.run(
                        [
                            "ffmpeg", "-y", "-hide_banner", "-f", "lavfi",
                            "-i", f"color=c=black:s=736x416:r=24:d={pause_n / 24.0 + 0.1:.3f}",
                            "-vf", f"trim=end_frame={pause_n},setpts=N/(24*TB),format=yuv420p",
                            "-c:v", "libx264", "-preset", preset, "-crf", crf,
                            "-pix_fmt", "yuv420p", "-r", "24", "-video_track_timescale", "12288",
                            str(black_path),
                        ],
                        capture_output=True, text=True, timeout=120, check=True,
                    )
                    groups[-1]["paths"].extend([black_path, part_path])
                    groups[-1]["frames"] += pause_n + part_frames
                elif trans == "dissolve":
                    groups.append({"paths": [part_path], "frames": part_frames, "join_trans": "dissolve", "join_item": curr_item})
                else:
                    groups[-1]["paths"].append(part_path)
                    groups[-1]["frames"] += part_frames

            group_outputs: list[tuple[Path, int, dict[str, Any] | None]] = []
            for gi, grp in enumerate(groups):
                g_out = temp_dir / f"group_{gi:04d}.mov"
                _concat_video_lossless(grp["paths"], g_out, temp_dir / f"group_{gi:04d}.txt")
                group_outputs.append((g_out, _exact_video_frames(_probe(g_out)), grp["join_item"]))

            cur_path, cur_frames, _ = group_outputs[0]
            for gi in range(1, len(group_outputs)):
                right_path, right_frames, join_item = group_outputs[gi]
                d_f = min(DISSOLVE_FRAMES, max(2, min(cur_frames, right_frames) // 3))
                if join_item is not None:
                    join_item["dissolve_overlap_frames"] = d_f
                merged_path = temp_dir / f"xfade_{gi:04d}.mov"
                _xfade_video_dissolve(cur_path, cur_frames, right_path, d_f, merged_path, preset=preset, crf=crf)
                cur_path = merged_path
                cur_frames = _exact_video_frames(_probe(cur_path))
            intermediate = cur_path
            timeline_frames = cur_frames
        else:
            intermediate = temp_dir / "joined.mov"
            _concat_video_lossless(normalized_paths, intermediate, temp_dir / "normalized.concat.txt")

        if leveled:
            _level_and_crossfade(
                report["media"],
                normalized_paths,
                intermediate,
                output,
                apply_limiter=True,
                total_timeline_frames=timeline_frames if cinematic_active else None,
            )
        else:
            cmd = ["ffmpeg", "-y", "-hide_banner", "-i", str(intermediate)]
            chains: list[str] = []
            for idx, item in enumerate(report["media"], 1):
                cmd += ["-vn", "-i", str(item["path"])]
                snapped = item.get("trim_snapped") if isinstance(item.get("trim_snapped"), dict) else None
                sf = int((snapped or {}).get("start_frame") or round(float((item.get("trim") or {}).get("start_sec") or 0.0) * 24))
                nf = int(item["exact_frames"])
                chains.append(
                    f"[{idx}:a]aresample=48000:async=1:first_pts=0,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                    f"apad,atrim=start_sample={sf * 2000}:end_sample={(sf + nf) * 2000},asetpts=PTS-STARTPTS[a{idx}]"
                )
            cat = "".join(f"[a{i}]" for i in range(1, len(report["media"]) + 1))
            chains.append(
                f"{cat}concat=n={len(report['media'])}:v=0:a=1,"
                f"loudnorm=I=-16:TP=-1.5:LRA=11:linear=true,aresample=48000,"
                f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"apad,atrim=end_sample={total_exact_frames * 2000},asetpts=PTS-STARTPTS[aout]"
            )
            fc_file = temp_dir / f".fc_{uuid.uuid4().hex}.txt"
            fc_file.write_text(";".join(chains), encoding="utf-8")
            cmd += [
                "-filter_complex_script", str(fc_file),
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart", str(output),
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, check=False)
            if result.returncode != 0:
                raise EpisodeAssemblyError(f"FFmpeg mastering failed: {result.stderr.strip()[-500:]}")
    probe = _probe(output)
    streams = probe.get("streams", [])
    video: dict[str, Any] = next(
        (item for item in streams if item.get("codec_type") == "video"), {}
    )
    audio: dict[str, Any] = next(
        (item for item in streams if item.get("codec_type") == "audio"), {}
    )
    if (
        video.get("width") != 736 or video.get("height") != 416
        or video.get("r_frame_rate") != "24/1"
        or video.get("codec_name") != "h264"
        or video.get("pix_fmt") != "yuv420p"
        or audio.get("codec_name") != "aac"
        or audio.get("sample_rate") != "48000" or audio.get("channels") != 2
        or audio.get("channel_layout") != "stereo"
        or "mp4" not in str(probe.get("format", {}).get("format_name", "")).split(",")
    ):
        raise EpisodeAssemblyError("assembled output does not satisfy the deterministic media profile")
    return output, {
        "path": str(output),
        "sha256": _sha256(output),
        "size_bytes": output.stat().st_size,
        "probe": probe,
        "assembly_profile": ASSEMBLY_PROFILE,
    }


def run_assembly(
    session: Session, episode: Episode, settings: AppSettings, kind: AssemblyKind
) -> AssemblyRun:
    run = AssemblyRun(
        episode_id=episode.id,
        run_key=f"{kind.lower()}:{uuid.uuid4()}",
        kind=kind,
        status="RUNNING",
        source_snapshot_json={},
        qc_report_json={},
    )
    session.add(run)
    session.flush()
    report = validate_episode(session, episode, settings)
    run.source_snapshot_json = {
        "episode_id": str(episode.id),
        "clips": [
            {"clip_index": item["clip_index"], "sha256": item["sha256"]} for item in report["media"]
        ],
    }
    run.qc_report_json = report
    if not report["passed"]:
        run.status = "FAILED"
        run.completed_at = datetime.now(UTC)
        return run
    if kind == "VALIDATION":
        run.status = "PASSED"
        run.completed_at = datetime.now(UTC)
        return run
    try:
        output, metadata = _export(settings, episode, report, kind, run.id)
    except (EpisodeAssemblyError, OSError, subprocess.SubprocessError) as exc:
        run.status = "FAILED"
        run.qc_report_json = {**report, "export_error": str(exc)}
    else:
        run.status = "PASSED"
        run.output_path = str(output)
        run.output_sha256 = metadata["sha256"]
        run.output_size_bytes = metadata["size_bytes"]
        run.output_duration_sec = float(metadata["probe"].get("format", {}).get("duration", 0) or 0)
        manifest = {
            "schema_version": 1,
            "assembly_run_id": str(run.id),
            "episode_id": str(episode.id),
            "kind": kind,
            "source_snapshot": run.source_snapshot_json,
            "qc_report": report,
            "output": metadata,
            "generated_at": datetime.now(UTC).isoformat(),
        }
        manifest_path = output.parent / "assembly_manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        run.qc_report_json = {**report, "output": {**metadata, "manifest_path": str(manifest_path)}}
    run.completed_at = datetime.now(UTC)
    return run
