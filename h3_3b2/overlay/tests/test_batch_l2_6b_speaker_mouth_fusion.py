"""Batch L2.6B -- turn alignment, voice reference competition, face-track,
mouth-activity, fusion, and same-speaker/handoff regression suite.

All logic here is pure Python (no torch/speechbrain/pyannote/cv2
dependency) -- the qualification report holds the real, live-model
evidence (duration-bucket calibration, real face/mouth motion proxy
measurements) that this repo's backend .venv cannot execute directly.
"""

from __future__ import annotations

from h3_studio.production.qc_speaker_mouth_fusion import (
    OBSERVED_MINIMUM_RELIABLE_DURATION_SEC,
    align_expected_turns_to_asr,
    build_all_speaker_transitions,
    build_face_track_observation,
    build_speaker_mouth_fusion_evidence,
    classify_mouth_activity,
    classify_speaker_transition,
    evaluate_voice_reference_competition,
)

# ---------------------------------------------------------------------------
# Turn alignment (Section 6-7)
# ---------------------------------------------------------------------------


def test_align_expected_turn_found_exactly() -> None:
    turns = [{"speaker_key": "s1", "text": "You made it!"}, {"speaker_key": "s2", "text": "Never missed it."}]
    segments = [
        {"start": 0.0, "end": 1.2, "text": "You made it?"},
        {"start": 1.5, "end": 2.8, "text": "Never missed it."},
    ]
    windows, unexpected = align_expected_turns_to_asr(turns, segments)
    assert len(windows) == 2
    assert windows[0].alignment_status in {"EXPECTED_TURN_FOUND", "EXPECTED_TURN_PARTIALLY_FOUND"}
    assert windows[0].speech_start == 0.0
    assert windows[1].speech_start == 1.5
    assert unexpected == ()


def test_align_missing_turn_when_no_matching_speech() -> None:
    turns = [{"speaker_key": "s1", "text": "This line was never spoken aloud"}]
    segments = [{"start": 0.0, "end": 1.0, "text": "completely unrelated audio"}]
    windows, _ = align_expected_turns_to_asr(turns, segments)
    assert windows[0].alignment_status == "MISSING_TURN"
    assert windows[0].usable_duration == 0.0
    assert windows[0].timing_confidence == "NONE"


def test_align_extra_unexpected_speech_reported_separately() -> None:
    turns = [{"speaker_key": "s1", "text": "Hello there"}]
    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello there"},
        {"start": 2.0, "end": 3.0, "text": "unexpected extra remark"},
    ]
    windows, unexpected = align_expected_turns_to_asr(turns, segments)
    assert len(windows) == 1
    assert windows[0].alignment_status == "EXPECTED_TURN_FOUND"
    assert len(unexpected) == 1
    assert unexpected[0].observed_text == "unexpected extra remark"


def test_align_sequential_never_goes_backward() -> None:
    """Two turns with identical text must bind to two DIFFERENT, ordered
    segments, never the same segment twice."""
    turns = [{"speaker_key": "s1", "text": "okay"}, {"speaker_key": "s2", "text": "okay"}]
    segments = [{"start": 0.0, "end": 0.5, "text": "okay"}, {"start": 1.0, "end": 1.5, "text": "okay"}]
    windows, _ = align_expected_turns_to_asr(turns, segments)
    assert windows[0].matched_segment_indexes == (0,)
    assert windows[1].matched_segment_indexes == (1,)


# ---------------------------------------------------------------------------
# Voice reference competition (Section 8-9)
# ---------------------------------------------------------------------------


def test_reference_competition_best_runner_up_margin() -> None:
    result = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="s1",
        scores_by_speaker_key={"s1": 0.53, "s2": 0.15, "s3": 0.20},
        single_speaker_segment=True,
    )
    assert result.best_match_speaker_key == "s1"
    assert result.runner_up_speaker_key == "s3"
    assert result.margin is not None and result.margin > 0
    assert result.expected_speaker_rank == 1
    assert result.reliability_state == "RELIABLE"


def test_reference_competition_expected_speaker_not_best_match() -> None:
    result = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="s1",
        scores_by_speaker_key={"s1": 0.20, "s2": 0.60},
        single_speaker_segment=True,
    )
    assert result.best_match_speaker_key == "s2"
    assert result.expected_speaker_key == "s1"
    assert result.expected_speaker_rank == 2
    assert result.expected_speaker_score == 0.20


def test_reference_competition_low_duration_flagged() -> None:
    result = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=OBSERVED_MINIMUM_RELIABLE_DURATION_SEC - 0.1, expected_speaker_key="s1",
        scores_by_speaker_key={"s1": 0.53, "s2": 0.15}, single_speaker_segment=True,
    )
    assert result.reliability_state == "LOW_DURATION"


def test_reference_competition_ambiguous_margin() -> None:
    result = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="s1",
        scores_by_speaker_key={"s1": 0.50, "s2": 0.49}, single_speaker_segment=True,
    )
    assert result.reliability_state == "AMBIGUOUS_MATCH"


def test_reference_competition_multi_speaker_unsegmented_guard() -> None:
    """Section 9 -- L2.6A invariant preserved: a mixed-speaker whole clip
    must never be scored as though it were a clean single-speaker segment."""
    result = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=5.0, expected_speaker_key="s1",
        scores_by_speaker_key={"s1": 0.9, "s2": 0.1}, single_speaker_segment=False,
    )
    assert result.reliability_state == "MULTI_SPEAKER_UNSEGMENTED"
    assert result.best_match_speaker_key is None


def test_reference_competition_no_valid_audio() -> None:
    result = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=0.0, expected_speaker_key="s1",
        scores_by_speaker_key={}, single_speaker_segment=True,
    )
    assert result.reliability_state == "NO_VALID_AUDIO"


def test_reference_competition_never_hardcodes_two_speakers() -> None:
    result = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="s3",
        scores_by_speaker_key={"s1": 0.1, "s2": 0.2, "s3": 0.6, "s4": 0.3, "s5": 0.05},
        single_speaker_segment=True,
    )
    assert result.expected_speaker_rank == 1
    assert len(result.scores_by_speaker_key) == 5


# ---------------------------------------------------------------------------
# Face track (Section 10-11)
# ---------------------------------------------------------------------------


def test_face_track_identified() -> None:
    track = build_face_track_observation(
        character_subject_key="luca", sampled_frames=10, frame_similarities=[0.7, 0.75, 0.8, 0.72, None, 0.68, 0.7, 0.71, 0.69, 0.73]
    )
    assert track.identity_state == "IDENTIFIED"
    assert track.coverage_ratio == 0.9


def test_face_track_not_visible() -> None:
    track = build_face_track_observation(character_subject_key="luca", sampled_frames=10, frame_similarities=[None] * 10)
    assert track.identity_state == "NOT_VISIBLE"
    assert track.coverage_ratio == 0.0


def test_face_track_low_coverage_is_occluded_not_confident() -> None:
    track = build_face_track_observation(character_subject_key="luca", sampled_frames=10, frame_similarities=[None] * 9 + [0.2])
    assert track.identity_state == "OCCLUDED"
    assert track.coverage_ratio == 0.1


def test_face_track_position_independent() -> None:
    """No field on FaceTrackObservation encodes screen position at all."""
    track = build_face_track_observation(character_subject_key="alberto", sampled_frames=5, frame_similarities=[0.6] * 5)
    assert "left" not in track.model_dump_json().lower()
    assert "right" not in track.model_dump_json().lower()


# ---------------------------------------------------------------------------
# Mouth activity (Section 12-14)
# ---------------------------------------------------------------------------


def test_mouth_activity_active() -> None:
    obs = classify_mouth_activity(
        character_subject_key="luca", window_start=0.0, window_end=1.0,
        motion_energy_samples=[10.0, 12.0, 9.0, 11.0], active_energy_threshold=5.0,
    )
    assert obs.activity_state == "ACTIVE"
    assert obs.mouth_observable is True


def test_mouth_activity_inactive() -> None:
    obs = classify_mouth_activity(
        character_subject_key="luca", window_start=0.0, window_end=1.0,
        motion_energy_samples=[0.5, 0.4, 0.6, 0.3], active_energy_threshold=5.0,
    )
    assert obs.activity_state == "INACTIVE"


def test_mouth_activity_not_observable() -> None:
    obs = classify_mouth_activity(
        character_subject_key="luca", window_start=0.0, window_end=1.0,
        motion_energy_samples=[None, None, None], active_energy_threshold=5.0,
    )
    assert obs.activity_state == "NOT_OBSERVABLE"
    assert obs.mouth_observable is False


def test_mouth_activity_low_coverage_is_ambiguous_not_confident() -> None:
    """Section 25: low coverage must never look as confident as high coverage."""
    obs = classify_mouth_activity(
        character_subject_key="luca", window_start=0.0, window_end=1.0,
        motion_energy_samples=[10.0, None, None, None, None, None, None, None],
        active_energy_threshold=5.0,
    )
    assert obs.activity_state == "AMBIGUOUS"
    assert obs.coverage_ratio == 0.125


# ---------------------------------------------------------------------------
# Fusion evidence (Sections 15-17)
# ---------------------------------------------------------------------------


def _turn() -> object:
    windows, _ = align_expected_turns_to_asr(
        [{"speaker_key": "luca", "text": "hello"}], [{"start": 0.0, "end": 1.0, "text": "hello"}]
    )
    return windows[0]


def test_fusion_correct_expected_mouth_active() -> None:
    turn = _turn()
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=1.0, expected_speaker_key="luca",
        scores_by_speaker_key={"luca": 0.6, "alberto": 0.1}, single_speaker_segment=True,
    )
    luca_track = build_face_track_observation(character_subject_key="luca", sampled_frames=5, frame_similarities=[0.7] * 5)
    luca_mouth = classify_mouth_activity(character_subject_key="luca", window_start=0.0, window_end=1.0, motion_energy_samples=[10.0] * 5, active_energy_threshold=5.0)
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="luca",
        face_tracks=(luca_track,), expected_character_mouth=luca_mouth, listener_mouths=(),
    )
    assert "CORRECT_EXPECTED_MOUTH_ACTIVE" in evidence.states
    assert evidence.conflicts == ()


def test_fusion_wrong_character_mouth_active() -> None:
    turn = _turn()
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=1.0, expected_speaker_key="luca",
        scores_by_speaker_key={"luca": 0.6, "alberto": 0.1}, single_speaker_segment=True,
    )
    luca_track = build_face_track_observation(character_subject_key="luca", sampled_frames=5, frame_similarities=[0.7] * 5)
    alberto_track = build_face_track_observation(character_subject_key="alberto", sampled_frames=5, frame_similarities=[0.6] * 5)
    luca_mouth = classify_mouth_activity(character_subject_key="luca", window_start=0.0, window_end=1.0, motion_energy_samples=[1.0] * 5, active_energy_threshold=5.0)
    alberto_mouth = classify_mouth_activity(character_subject_key="alberto", window_start=0.0, window_end=1.0, motion_energy_samples=[10.0] * 5, active_energy_threshold=5.0)
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="luca",
        face_tracks=(luca_track, alberto_track), expected_character_mouth=luca_mouth, listener_mouths=(alberto_mouth,),
    )
    assert "WRONG_CHARACTER_MOUTH_ACTIVE" in evidence.states
    assert "EXPECTED_MOUTH_NOT_ACTIVE" in evidence.states


def test_fusion_listener_mouth_activity() -> None:
    turn = _turn()
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=1.0, expected_speaker_key="luca",
        scores_by_speaker_key={"luca": 0.6}, single_speaker_segment=True,
    )
    luca_track = build_face_track_observation(character_subject_key="luca", sampled_frames=5, frame_similarities=[0.7] * 5)
    alberto_track = build_face_track_observation(character_subject_key="alberto", sampled_frames=5, frame_similarities=[0.6] * 5)
    luca_mouth = classify_mouth_activity(character_subject_key="luca", window_start=0.0, window_end=1.0, motion_energy_samples=[10.0] * 5, active_energy_threshold=5.0)
    alberto_mouth = classify_mouth_activity(character_subject_key="alberto", window_start=0.0, window_end=1.0, motion_energy_samples=[8.0] * 5, active_energy_threshold=5.0)
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="luca",
        face_tracks=(luca_track, alberto_track), expected_character_mouth=luca_mouth, listener_mouths=(alberto_mouth,),
    )
    assert "LISTENER_SPEECHLIKE_MOUTH_ACTIVITY" in evidence.states
    assert "MULTIPLE_MOUTHS_ACTIVE" in evidence.states


def test_fusion_no_mouth_observable_when_expected_character_not_visible() -> None:
    turn = _turn()
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=1.0, expected_speaker_key="luca",
        scores_by_speaker_key={"luca": 0.6}, single_speaker_segment=True,
    )
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="luca",
        face_tracks=(), expected_character_mouth=None, listener_mouths=(),
    )
    assert "NO_MOUTH_OBSERVABLE" in evidence.states


def test_fusion_voice_mouth_conflict_recorded() -> None:
    turn = _turn()
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="luca",
        scores_by_speaker_key={"luca": 0.1, "alberto": 0.6}, single_speaker_segment=True,
    )
    luca_track = build_face_track_observation(character_subject_key="luca", sampled_frames=5, frame_similarities=[0.7] * 5)
    luca_mouth = classify_mouth_activity(character_subject_key="luca", window_start=0.0, window_end=1.0, motion_energy_samples=[10.0] * 5, active_energy_threshold=5.0)
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="luca",
        face_tracks=(luca_track,), expected_character_mouth=luca_mouth, listener_mouths=(),
    )
    assert "VOICE_MOUTH_CONFLICT" in evidence.states
    assert len(evidence.conflicts) == 1
    assert evidence.conflicts[0].voice_says == "alberto"


def test_fusion_coverage_never_hidden() -> None:
    turn = _turn()
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=1.0, expected_speaker_key="luca",
        scores_by_speaker_key={"luca": 0.6}, single_speaker_segment=True,
    )
    low_coverage_track = build_face_track_observation(character_subject_key="luca", sampled_frames=10, frame_similarities=[None] * 9 + [0.6])
    evidence = build_speaker_mouth_fusion_evidence(
        turn=turn, voice=voice, expected_character_subject_key="luca",
        face_tracks=(low_coverage_track,), expected_character_mouth=None, listener_mouths=(),
    )
    assert evidence.coverage < 0.2


# ---------------------------------------------------------------------------
# Same-speaker continuation vs. cross-speaker handoff (Sections 18-19)
# ---------------------------------------------------------------------------


def test_same_speaker_continuation_differentiated() -> None:
    windows, _ = align_expected_turns_to_asr(
        [{"speaker_key": "luca", "text": "and then"}, {"speaker_key": "luca", "text": "we ran"}],
        [{"start": 0.0, "end": 1.0, "text": "and then"}, {"start": 1.1, "end": 2.0, "text": "we ran"}],
    )
    evidence = classify_speaker_transition(windows[0], windows[1])
    assert evidence.transition_type == "SAME_SPEAKER_CONTINUATION"


def test_cross_speaker_handoff_differentiated() -> None:
    windows, _ = align_expected_turns_to_asr(
        [{"speaker_key": "luca", "text": "you made it"}, {"speaker_key": "alberto", "text": "never missed it"}],
        [{"start": 0.0, "end": 1.0, "text": "you made it"}, {"start": 1.5, "end": 2.5, "text": "never missed it"}],
    )
    evidence = classify_speaker_transition(windows[0], windows[1])
    assert evidence.transition_type == "CROSS_SPEAKER_HANDOFF"
    assert evidence.silence_gap == 0.5


def test_first_turn_has_no_predecessor_transition() -> None:
    windows, _ = align_expected_turns_to_asr(
        [{"speaker_key": "luca", "text": "hi"}], [{"start": 0.0, "end": 0.5, "text": "hi"}]
    )
    transitions = build_all_speaker_transitions(windows)
    assert transitions[0].transition_type == "NOT_APPLICABLE"
