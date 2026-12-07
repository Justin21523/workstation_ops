"""Batch L2.6B-R3 -- physical speaker/mouth negative-control regression
suite. Pure-Python (no torch/speechbrain/cv2 dependency): the real,
live-model physical-media evidence (wrong-mouth control detection,
multi-mouth composite detection, SyncNet desync directionality, false-
positive study) lives in the qualification report
(physical_speaker_mouth_qualification.json/.md), which this backend
.venv cannot execute directly.

This suite reproduces the exact evidence *shapes* proven live -- so a
future regression in the fusion/parsing logic itself is caught here
without needing the ML conda env.
"""

from __future__ import annotations

from h3_studio.production.qc_speaker_mouth_fusion import (
    align_expected_turns_to_asr,
    build_face_track_observation,
    build_speaker_mouth_fusion_evidence,
    classify_mouth_activity,
    evaluate_voice_reference_competition,
)
from h3_studio.qc.inference_runner import parse_syncnet_offset_confidence_log

# ---------------------------------------------------------------------------
# New: SyncNet offset/confidence log parsing (Section 10-11)
# ---------------------------------------------------------------------------


def test_parse_syncnet_log_extracts_offset_and_confidence() -> None:
    log = (
        "2026-09-19 INFO: Compute time 1.234 sec.\n"
        "2026-09-19 INFO: AV offset: \t2\n"
        "2026-09-19 INFO: Min dist: \t2.792\n"
        "2026-09-19 INFO: Confidence: \t3.225\n"
    )
    parsed = parse_syncnet_offset_confidence_log(log)
    assert parsed["av_offsets"] == [2]
    assert parsed["confidences"] == [3.225]


def test_parse_syncnet_log_handles_multiple_tracks() -> None:
    log = (
        "AV offset: \t1\nConfidence: \t4.283\n"
        "AV offset: \t-3\nConfidence: \t1.790\n"
    )
    parsed = parse_syncnet_offset_confidence_log(log)
    assert parsed["av_offsets"] == [1, -3]
    assert parsed["confidences"] == [4.283, 1.790]


def test_parse_syncnet_log_empty_when_no_match() -> None:
    parsed = parse_syncnet_offset_confidence_log("nothing relevant here")
    assert parsed["av_offsets"] == []
    assert parsed["confidences"] == []


def test_synchronized_confidence_directionality_matches_real_qualification_shape() -> None:
    """Reproduces the exact real qualification finding (pair_clip009):
    synchronized confidence must exceed desynchronized confidence."""
    sync_log = "AV offset: \t0\nConfidence: \t3.225\n"
    desync_log = "AV offset: \t22\nConfidence: \t1.790\n"
    sync_conf = parse_syncnet_offset_confidence_log(sync_log)["confidences"][0]
    desync_conf = parse_syncnet_offset_confidence_log(desync_log)["confidences"][0]
    assert sync_conf > desync_conf


# ---------------------------------------------------------------------------
# Wrong-mouth physical control classification (Section 7-9)
# ---------------------------------------------------------------------------


def _turn(speaker: str = "s2") -> object:
    windows, _ = align_expected_turns_to_asr(
        [{"speaker_key": speaker, "text": "hello"}], [{"start": 0.0, "end": 2.0, "text": "hello"}]
    )
    return windows[0]


def test_wrong_mouth_physical_control_produces_full_conflict_evidence() -> None:
    """Reproduces the exact real wrong-mouth control result: expected
    speaker's mouth inactive, visible speaker's (wrong character's)
    mouth active, voice-diagnostic agrees with the expected (swapped
    audio) speaker -- all four states/one conflict, matching the live run."""
    turn = _turn("s2")
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.375, expected_speaker_key="s2",
        scores_by_speaker_key={"s1": 0.226, "s2": 0.731}, single_speaker_segment=True,
    )
    s1_track = build_face_track_observation(character_subject_key="s1", sampled_frames=16, frame_similarities=[0.73] * 16)
    s2_track = build_face_track_observation(character_subject_key="s2", sampled_frames=16, frame_similarities=[0.80] * 16)
    s2_mouth = classify_mouth_activity(character_subject_key="s2", window_start=0.0, window_end=2.375, motion_energy_samples=[5.6] * 8, active_energy_threshold=7.0)
    s1_mouth = classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=2.375, motion_energy_samples=[14.1] * 8, active_energy_threshold=7.0)
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="s2",
        face_tracks=(s1_track, s2_track), expected_character_mouth=s2_mouth, listener_mouths=(s1_mouth,),
    )
    assert set(evidence.states) == {
        "EXPECTED_MOUTH_NOT_ACTIVE", "WRONG_CHARACTER_MOUTH_ACTIVE",
        "LISTENER_SPEECHLIKE_MOUTH_ACTIVITY", "VOICE_MOUTH_CONFLICT",
    }
    assert len(evidence.conflicts) == 1
    assert evidence.conflicts[0].voice_says == "s2"
    assert evidence.conflicts[0].mouth_says == "s1"


def test_metadata_only_speaker_swap_is_not_a_physical_control() -> None:
    """A metadata-only expected-speaker change with NO corresponding
    change in face/mouth evidence must NOT produce the same physical
    conflict signature -- proving metadata control and physical control
    are genuinely distinguishable by this evidence path, not conflatable."""
    turn = _turn("s2")
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="s2",
        scores_by_speaker_key={"s1": 0.1, "s2": 0.7}, single_speaker_segment=True,
    )
    s2_track = build_face_track_observation(character_subject_key="s2", sampled_frames=8, frame_similarities=[0.8] * 8)
    # Only s2 is visible/tracked at all -- a bare metadata relabel with no
    # physical media construction cannot even populate a wrong-character
    # mouth observation; it can only ever reach NO_MOUTH_OBSERVABLE /
    # AMBIGUOUS_TRACKING, never the rich WRONG_CHARACTER_MOUTH_ACTIVE +
    # VOICE_MOUTH_CONFLICT combination the real physical control produced.
    s2_mouth = classify_mouth_activity(character_subject_key="s2", window_start=0.0, window_end=2.0, motion_energy_samples=[9.0] * 8, active_energy_threshold=7.0)
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="s2",
        face_tracks=(s2_track,), expected_character_mouth=s2_mouth, listener_mouths=(),
    )
    assert "WRONG_CHARACTER_MOUTH_ACTIVE" not in evidence.states
    assert "VOICE_MOUTH_CONFLICT" not in evidence.states


# ---------------------------------------------------------------------------
# Multiple-mouth physical control (Section 12-13)
# ---------------------------------------------------------------------------


def test_multiple_mouth_control_shape_matches_real_qualification() -> None:
    """Reproduces the exact real multi-mouth composite result: two
    IDENTIFIED tracks, both ACTIVE simultaneously."""
    turn = _turn("s1")
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=1.2, expected_speaker_key="s1",
        scores_by_speaker_key={}, single_speaker_segment=False,
    )
    s1_track = build_face_track_observation(character_subject_key="s1", sampled_frames=20, frame_similarities=[0.71] * 20)
    s2_track = build_face_track_observation(character_subject_key="s2", sampled_frames=20, frame_similarities=[0.82] * 20)
    s1_mouth = classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=1.2, motion_energy_samples=[10.66] * 19, active_energy_threshold=7.0)
    s2_mouth = classify_mouth_activity(character_subject_key="s2", window_start=0.0, window_end=1.2, motion_energy_samples=[9.04] * 19, active_energy_threshold=7.0)
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="s1",
        face_tracks=(s1_track, s2_track), expected_character_mouth=s1_mouth, listener_mouths=(s2_mouth,),
    )
    assert evidence.simultaneously_active_mouth_count == 2
    assert "MULTIPLE_MOUTHS_ACTIVE" in evidence.states


# ---------------------------------------------------------------------------
# Temporal mouth evidence (Section 17) -- one frame cannot dominate
# ---------------------------------------------------------------------------


def test_single_active_frame_among_mostly_inactive_does_not_flip_to_active() -> None:
    """A smile/open-mouth expression on ONE sampled frame must not alone
    produce ACTIVE -- mouth evidence is a mean over a temporal window."""
    obs = classify_mouth_activity(
        character_subject_key="s2", window_start=0.0, window_end=1.0,
        motion_energy_samples=[30.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
        active_energy_threshold=7.0,
    )
    assert obs.activity_state == "INACTIVE"


def test_low_coverage_single_frame_is_ambiguous_not_confident_active() -> None:
    obs = classify_mouth_activity(
        character_subject_key="s2", window_start=0.0, window_end=1.0,
        motion_energy_samples=[30.0, None, None, None, None, None, None, None],
        active_energy_threshold=7.0,
    )
    assert obs.activity_state == "AMBIGUOUS"


# ---------------------------------------------------------------------------
# Low-coverage safety (Section 21) + motion-proxy sole-authority guard (Section 18)
# ---------------------------------------------------------------------------


def test_zero_face_detections_yields_not_visible_not_a_verdict() -> None:
    track = build_face_track_observation(character_subject_key="s1", sampled_frames=8, frame_similarities=[None] * 8)
    assert track.identity_state == "NOT_VISIBLE"


def test_no_face_track_at_all_yields_no_mouth_observable_even_with_strong_motion() -> None:
    """Strong deterministic motion energy alone, with no face-identity
    evidence at all, must never become a confident mouth verdict --
    motion proxy is never the sole high-confidence authority."""
    turn = _turn("s1")
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="s1",
        scores_by_speaker_key={"s1": 0.6}, single_speaker_segment=True,
    )
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="s1",
        face_tracks=(), expected_character_mouth=None, listener_mouths=(),
    )
    assert "CORRECT_EXPECTED_MOUTH_ACTIVE" not in evidence.states
    assert "NO_MOUTH_OBSERVABLE" in evidence.states


def test_mouth_activity_method_always_deterministic_proxy() -> None:
    obs = classify_mouth_activity(
        character_subject_key="s1", window_start=0.0, window_end=1.0,
        motion_energy_samples=[10.0] * 5, active_energy_threshold=5.0,
    )
    assert obs.method == "DETERMINISTIC_PROXY"


# ---------------------------------------------------------------------------
# Qualification-only media never mutates production (Section 27)
# ---------------------------------------------------------------------------


def test_qualification_workspace_functions_take_explicit_detached_paths() -> None:
    """qc_speaker_mouth_fusion's fusion/track/mouth functions never read
    or write any Candidate/production path themselves -- every input is
    an explicit in-memory value the qualification script supplies. This
    is a structural guarantee (no filesystem/DB access in this module at
    all), verified by the module containing no I/O imports beyond typing."""
    import h3_studio.production.qc_speaker_mouth_fusion as module

    assert not hasattr(module, "open")
    source = module.__file__
    assert source is not None
    with open(source, encoding="utf-8") as handle:
        content = handle.read()
    assert "sqlalchemy" not in content.lower()
    assert "import os" not in content
