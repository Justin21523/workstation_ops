"""LF2-R4T-F13 section L: deterministic content-profile telemetry.

Fields derived from a keyword/text heuristic must be explicitly tagged
HEURISTIC in their own *_basis field, and motion_class derived from the
existing OpenCV proxy must be tagged PROXY -- never REAL_MODEL.
"""

from __future__ import annotations

from h3_studio.production.content_profile import build_candidate_content_profile


def test_silent_solo_clip_profile() -> None:
    profile = build_candidate_content_profile(
        clip_spec_json={
            "dialogue_turns": [],
            "intentional_vocal_events": [],
            "bindings": [{"speaker_key": "s1"}],
            "present_subject_keys": ["s1"],
            "actions": "Luca walks quietly toward the harbor.",
            "camera": "static medium shot",
        },
        workflow_profile_id="wf-1",
        video_context=22,
        audio_context=5,
        retry_action=None,
    )
    assert profile.speech_mode == "SILENT"
    assert profile.subject_count == 1
    assert profile.active_speaker_count == 0
    assert profile.speaker_handoff_count == 0
    assert profile.interaction_class == "SOLO"
    assert profile.interaction_class_basis == "HEURISTIC"
    assert profile.camera_motion_class == "STATIC"
    assert profile.camera_motion_class_basis == "HEURISTIC"
    assert profile.motion_class is None  # not yet measured (pre-render)


def test_two_speaker_handoff_and_physical_contact_detection() -> None:
    profile = build_candidate_content_profile(
        clip_spec_json={
            "dialogue_turns": [
                {"order": 1, "speaker_key": "s1", "text": "You're here!"},
                {"order": 2, "speaker_key": "s2", "text": "Obviously!"},
            ],
            "intentional_vocal_events": [],
            "bindings": [{"speaker_key": "s1"}, {"speaker_key": "s2"}],
            "present_subject_keys": ["s1", "s2"],
            "actions": "They hug tightly, laughing with relief.",
            "camera": "gentle lateral tracking following both boys",
        },
        video_context=22,
        audio_context=22,
    )
    assert profile.speech_mode == "SPEECH"
    assert profile.subject_count == 2
    assert profile.active_speaker_count == 2
    assert profile.speaker_handoff_count == 1
    assert profile.dialogue_word_count == 3
    assert profile.interaction_class == "PHYSICAL_CONTACT"
    assert profile.camera_motion_class == "MOVING"


def test_motion_class_is_proxy_tagged_not_real_model() -> None:
    profile = build_candidate_content_profile(
        clip_spec_json={"bindings": []},
        motion_mean=1.0,
    )
    assert profile.motion_class == "LOW"
    assert profile.motion_class_basis == "PROXY"

    profile_high = build_candidate_content_profile(
        clip_spec_json={"bindings": []},
        motion_mean=20.0,
    )
    assert profile_high.motion_class == "HIGH"
    assert profile_high.motion_class_basis == "PROXY"


def test_retry_strategy_from_enum_value() -> None:
    from h3_studio.domain.enums import RetryAction

    profile = build_candidate_content_profile(
        clip_spec_json={"bindings": []},
        retry_action=RetryAction.REROLL,
    )
    assert profile.retry_strategy == RetryAction.REROLL.value
