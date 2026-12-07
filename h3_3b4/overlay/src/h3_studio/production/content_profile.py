"""LF2-R4T-F13 section L: deterministic (non-LLM) Candidate content-profile
telemetry for content-class failure-rate collection at scale.

Six Clips were not enough to infer which kinds of content fail most often
(per the F12 report). This module derives a ``CandidateContentProfile`` for
every Candidate from data already on hand -- the compiled ``ExecutableClipSpec``
and existing QC evidence -- with zero new LLM calls. It is TELEMETRY ONLY
this milestone: fields derived from a keyword/text heuristic (``interaction_class``,
``camera_motion_class``) are explicitly tagged ``"HEURISTIC"`` in their own
``*_basis`` field and must never be treated as Story authority or a QC
BLOCKING decision.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

_PHYSICAL_CONTACT_RE = re.compile(
    r"\b(?:hug(?:s|ging|ged)?|embrac(?:e|es|ing|ed)|touch(?:es|ing|ed)?|"
    r"held?|holding|grab(?:s|bing|bed)?|bump(?:s|ing|ed)?|"
    r"kiss(?:es|ing|ed)?|carr(?:y|ies|ying|ied))\b",
    re.IGNORECASE,
)
_CAMERA_MOTION_RE = re.compile(
    r"\b(?:tracking|pan(?:s|ning)?|push[- ]in|dolly|handheld|orbit(?:s|ing)?|"
    r"drift(?:s|ing)?|zoom(?:s|ing)?)\b",
    re.IGNORECASE,
)
_CAMERA_STATIC_RE = re.compile(r"\b(?:static|steady|locked|fixed)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class CandidateContentProfile:
    schema_version: str = "f13-content-profile-v1"
    speech_mode: str = "SILENT"
    subject_count: int = 0
    active_speaker_count: int = 0
    speaker_handoff_count: int = 0
    dialogue_word_count: int = 0
    dramatic_unit_type: str | None = None
    interaction_class: str = "SOLO"
    interaction_class_basis: str = "HEURISTIC"
    motion_class: str | None = None
    motion_class_basis: str | None = None
    camera_motion_class: str = "UNKNOWN"
    camera_motion_class_basis: str = "HEURISTIC"
    workflow_profile_id: str | None = None
    video_context: int | None = None
    audio_context: int | None = None
    retry_strategy: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _speaker_handoff_count(turns: list[dict[str, Any]]) -> int:
    ordered = sorted(turns, key=lambda item: item.get("order", 0))
    handoffs = 0
    previous: str | None = None
    for turn in ordered:
        speaker = str(turn.get("speaker_key") or "")
        if previous is not None and speaker != previous:
            handoffs += 1
        previous = speaker
    return handoffs


def _interaction_class(*, subject_count: int, present_count: int, actions_text: str) -> str:
    if _PHYSICAL_CONTACT_RE.search(actions_text):
        return "PHYSICAL_CONTACT"
    effective = present_count or subject_count
    if effective <= 1:
        return "SOLO"
    if effective >= 2:
        # Two-or-more visible subjects: PASSIVE unless the actions text
        # itself reads as a direct interaction (a very coarse heuristic --
        # presence of a second-person-directed verb near both subjects is
        # not attempted here; this stays a conservative default).
        return "TWO_CHARACTER_PASSIVE"
    return "SOLO"


def _camera_motion_class(camera_text: str) -> str:
    if _CAMERA_MOTION_RE.search(camera_text):
        return "MOVING"
    if _CAMERA_STATIC_RE.search(camera_text):
        return "STATIC"
    return "UNKNOWN"


def motion_class_from_proxy(motion_mean: float | None) -> tuple[str | None, str | None]:
    """Derive LOW/MEDIUM/HIGH from the existing OpenCV frame-difference
    proxy's motion_mean, when available. This is PROXY evidence (see
    qc/inference_runner.py's own `_run_visual_proxy` docstring), not a real
    motion-estimation model -- basis is tagged accordingly, never
    "REAL_MODEL"."""
    if motion_mean is None:
        return None, None
    if motion_mean < 3.0:
        return "LOW", "PROXY"
    if motion_mean < 8.0:
        return "MEDIUM", "PROXY"
    return "HIGH", "PROXY"


def build_candidate_content_profile(
    *,
    clip_spec_json: dict[str, Any],
    workflow_profile_id: Any = None,
    video_context: int | None = None,
    audio_context: int | None = None,
    retry_action: Any = None,
    motion_mean: float | None = None,
) -> CandidateContentProfile:
    """Build a CandidateContentProfile from a Candidate's already-persisted
    ExecutableClipSpec (as a plain dict, e.g. ``candidate.clip_spec_json``)
    and a few directly-available Candidate columns. No LLM call, no new
    inference -- purely a deterministic/heuristic projection of existing
    data, for content-class failure-rate telemetry."""
    dialogue_turns = list(clip_spec_json.get("dialogue_turns") or [])
    intentional_vocal_events = list(clip_spec_json.get("intentional_vocal_events") or [])
    bindings = list(clip_spec_json.get("bindings") or [])
    present_subject_keys = list(clip_spec_json.get("present_subject_keys") or [])
    actions_text = str(clip_spec_json.get("actions") or "")
    camera_text = str(clip_spec_json.get("camera") or "")

    speech_mode = "SPEECH" if (dialogue_turns or intentional_vocal_events) else "SILENT"
    active_speakers = {str(turn.get("speaker_key")) for turn in dialogue_turns if turn.get("speaker_key")}
    dialogue_word_count = sum(len(str(turn.get("text") or "").split()) for turn in dialogue_turns)
    subject_count = len(bindings)
    present_count = len(present_subject_keys) or subject_count

    motion_class, motion_basis = motion_class_from_proxy(motion_mean)

    return CandidateContentProfile(
        speech_mode=speech_mode,
        subject_count=subject_count,
        active_speaker_count=len(active_speakers),
        speaker_handoff_count=_speaker_handoff_count(dialogue_turns),
        dialogue_word_count=dialogue_word_count,
        dramatic_unit_type=clip_spec_json.get("progression_mode") or clip_spec_json.get("clip_mode"),
        interaction_class=_interaction_class(
            subject_count=subject_count, present_count=present_count, actions_text=actions_text
        ),
        interaction_class_basis="HEURISTIC",
        motion_class=motion_class,
        motion_class_basis=motion_basis,
        camera_motion_class=_camera_motion_class(camera_text),
        camera_motion_class_basis="HEURISTIC",
        workflow_profile_id=str(workflow_profile_id) if workflow_profile_id else None,
        video_context=video_context,
        audio_context=audio_context,
        retry_strategy=(
            retry_action.value if hasattr(retry_action, "value") else (str(retry_action) if retry_action else None)
        ),
    )
