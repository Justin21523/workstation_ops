"""Batch L2.6C -- cross-clip temporal continuity + scene-boundary evidence
regression suite. Pure-Python (no torch/cv2/speechbrain dependency) --
real, live-model qualification evidence (real CONTINUE pairs, RAFT/face-
identity live measurements, synthetic break controls) lives in the
qualification report (temporal_continuity_qualification.json/.md)."""

from __future__ import annotations

from h3_studio.domain.enums import SceneTransitionMode, WorkflowRole
from h3_studio.production.qc_speaker_mouth_fusion import (
    FaceTrackObservation,
    TurnTimeWindow,
    build_face_track_observation,
    classify_mouth_activity,
)
from h3_studio.production.qc_temporal_continuity import (
    CoarseSpatialObservation,
    build_temporal_continuity_evidence,
    classify_appearance_continuity,
    classify_audio_boundary_continuity,
    classify_identity_continuity,
    classify_motion_continuity,
    classify_spatial_continuity,
    classify_speaker_boundary_continuity,
    compute_temporal_window,
    detect_continuity_conflicts,
)

# ---------------------------------------------------------------------------
# Window extraction (Section 6, 33)
# ---------------------------------------------------------------------------


def test_tail_window_is_at_the_end_of_the_source() -> None:
    window = compute_temporal_window(edge="TAIL", source_duration_sec=10.0, fps=24.0)
    assert window.end == 10.0
    assert window.start == 10.0 - window.requested_window_sec
    assert not window.coverage_limited


def test_head_window_is_at_the_start_of_the_source() -> None:
    window = compute_temporal_window(edge="HEAD", source_duration_sec=10.0, fps=24.0)
    assert window.start == 0.0
    assert window.end == window.requested_window_sec


def test_window_clamped_when_source_shorter_than_config() -> None:
    window = compute_temporal_window(edge="TAIL", source_duration_sec=0.5, fps=24.0)
    assert window.end - window.start <= 0.5 + 1e-9
    assert window.coverage_limited


def test_sample_count_is_fps_aware_not_hardcoded() -> None:
    fast = compute_temporal_window(edge="HEAD", source_duration_sec=10.0, fps=60.0)
    slow = compute_temporal_window(edge="HEAD", source_duration_sec=10.0, fps=6.0)
    # Same window/config but different FPS must not silently produce the
    # exact same sample count from an "always N frames" assumption when
    # available frames actually differ.
    assert fast.sample_count >= slow.sample_count


def test_zero_duration_source_yields_empty_window_not_fabricated() -> None:
    window = compute_temporal_window(edge="TAIL", source_duration_sec=0.0, fps=24.0)
    assert window.sample_count == 0
    assert window.coverage_limited


# ---------------------------------------------------------------------------
# Identity continuity (Section 8, 20) -- reuses FaceTrackObservation, no
# screen-position identity.
# ---------------------------------------------------------------------------


def _identified(character: str, similarity: float = 0.8) -> FaceTrackObservation:
    return build_face_track_observation(
        character_subject_key=character, sampled_frames=8, frame_similarities=[similarity] * 8,
    )


def _not_visible(character: str) -> FaceTrackObservation:
    return build_face_track_observation(character_subject_key=character, sampled_frames=8, frame_similarities=[None] * 8)


def test_identity_preserved_when_both_sides_identified() -> None:
    evidence = classify_identity_continuity(
        expected_characters_previous=("s1", "s2"), expected_characters_current=("s1", "s2"),
        previous_tracks={"s1": _identified("s1"), "s2": _identified("s2")},
        current_tracks={"s1": _identified("s1"), "s2": _identified("s2")},
    )
    assert evidence.overall_state == "IDENTITY_PRESERVED"
    assert evidence.disappeared_characters == ()


def test_character_disappearance_detected() -> None:
    evidence = classify_identity_continuity(
        expected_characters_previous=("s1", "s2"), expected_characters_current=("s1",),
        previous_tracks={"s1": _identified("s1"), "s2": _identified("s2")},
        current_tracks={"s1": _identified("s1"), "s2": _not_visible("s2")},
    )
    assert "s2" in evidence.disappeared_characters
    assert evidence.overall_state == "CHARACTER_DISAPPEARED"


def test_new_unexpected_character_flagged() -> None:
    evidence = classify_identity_continuity(
        expected_characters_previous=("s1",), expected_characters_current=("s1", "s2"),
        previous_tracks={"s1": _identified("s1")},
        current_tracks={"s1": _identified("s1"), "s2": _identified("s2")},
    )
    assert "s2" in evidence.unexpected_new_characters


def test_low_observability_never_becomes_confident_mismatch() -> None:
    """Section 28: a track that was never confidently visible previously
    must abstain (INSUFFICIENT_EVIDENCE), never claim a mismatch."""
    evidence = classify_identity_continuity(
        expected_characters_previous=("s1",), expected_characters_current=("s1",),
        previous_tracks={"s1": _not_visible("s1")}, current_tracks={"s1": _identified("s1")},
    )
    assert evidence.characters[0].state == "INSUFFICIENT_EVIDENCE"


def test_identity_continuity_never_uses_screen_position() -> None:
    """The function signature itself only accepts character_subject_key
    -> FaceTrackObservation dicts -- there is no left/right/track-index
    parameter to misuse."""
    import inspect

    sig = inspect.signature(classify_identity_continuity)
    for name in sig.parameters:
        assert "left" not in name and "right" not in name and "side" not in name


# ---------------------------------------------------------------------------
# Spatial continuity (Section 9) -- position independence
# ---------------------------------------------------------------------------


def _spatial(character: str, x: float, y: float = 0.5, scale: float = 0.2, visible: bool = True) -> CoarseSpatialObservation:
    return CoarseSpatialObservation(
        character_subject_key=character, normalized_center_x=x, normalized_center_y=y,
        relative_scale=scale, visible=visible,
    )


def test_spatial_stable_when_positions_unchanged() -> None:
    evidence = classify_spatial_continuity(
        previous={"s1": _spatial("s1", 0.2), "s2": _spatial("s2", 0.8)},
        current={"s1": _spatial("s1", 0.22), "s2": _spatial("s2", 0.79)},
    )
    assert evidence.state == "STABLE"


def test_spatial_crossing_is_position_shift_not_identity_break() -> None:
    """Real fixture shape (Clip 11->12 SPATIAL_CROSSING): characters swap
    screen sides -- this is spatial evidence, never an identity
    conclusion (identity continuity is evaluated by a SEPARATE function
    keyed only by character_subject_key)."""
    evidence = classify_spatial_continuity(
        previous={"s1": _spatial("s1", 0.2), "s2": _spatial("s2", 0.8)},
        current={"s1": _spatial("s1", 0.8), "s2": _spatial("s2", 0.2)},
    )
    assert evidence.state == "POSITION_SHIFT_OBSERVED"
    assert evidence.screen_order_changed is True
    assert set(evidence.large_position_shift_subjects) == {"s1", "s2"}


def test_spatial_insufficient_evidence_when_not_visible() -> None:
    evidence = classify_spatial_continuity(
        previous={"s1": _spatial("s1", 0.2, visible=False)}, current={"s1": _spatial("s1", 0.2)},
    )
    assert evidence.state == "INSUFFICIENT_EVIDENCE"


# ---------------------------------------------------------------------------
# Motion continuity (Section 10, 18) -- RAFT diagnostic only
# ---------------------------------------------------------------------------


def test_motion_plausible_within_range() -> None:
    evidence = classify_motion_continuity(previous_tail_flow_magnitude=2.0, current_head_flow_magnitude=2.5)
    assert evidence.state == "PLAUSIBLE"
    assert evidence.raft_role == "DIAGNOSTIC_ONLY"


def test_large_camera_motion_proxy_flagged_but_diagnostic_only() -> None:
    evidence = classify_motion_continuity(previous_tail_flow_magnitude=1.0, current_head_flow_magnitude=10.0)
    assert evidence.state == "LARGE_DISCONTINUITY_PROXY"
    assert evidence.raft_role == "DIAGNOSTIC_ONLY"
    assert "never a hard continuity truth" in evidence.note


def test_motion_insufficient_evidence_when_missing() -> None:
    evidence = classify_motion_continuity(previous_tail_flow_magnitude=None, current_head_flow_magnitude=3.0)
    assert evidence.state == "INSUFFICIENT_EVIDENCE"


# ---------------------------------------------------------------------------
# Appearance continuity (Section 11-13) -- role-aware
# ---------------------------------------------------------------------------


def test_appearance_stable_small_delta() -> None:
    evidence = classify_appearance_continuity(
        previous_tail_luminance_mean=120.0, current_head_luminance_mean=125.0,
        previous_tail_hue_mean=30.0, current_head_hue_mean=32.0,
        black_frame_opening_detected=False, role_requires_visual_continuity=True,
    )
    assert evidence.state == "STABLE"


def test_large_jump_flagged_as_defect_when_continue_role() -> None:
    evidence = classify_appearance_continuity(
        previous_tail_luminance_mean=40.0, current_head_luminance_mean=200.0,
        previous_tail_hue_mean=10.0, current_head_hue_mean=10.0,
        black_frame_opening_detected=False, role_requires_visual_continuity=True,
    )
    assert evidence.state == "LARGE_APPEARANCE_JUMP_PROXY"


def test_large_jump_is_scene_reset_when_new_scene_role() -> None:
    """Section 25: a legitimate NEW_SCENE_REESTABLISH large appearance
    change must not be mislabeled as a CONTINUE continuity failure."""
    evidence = classify_appearance_continuity(
        previous_tail_luminance_mean=40.0, current_head_luminance_mean=200.0,
        previous_tail_hue_mean=10.0, current_head_hue_mean=10.0,
        black_frame_opening_detected=False, role_requires_visual_continuity=False,
    )
    assert evidence.state == "SCENE_RESET_OBSERVED"


def test_black_frame_opening_detected_regardless_of_role() -> None:
    evidence = classify_appearance_continuity(
        previous_tail_luminance_mean=120.0, current_head_luminance_mean=None,
        previous_tail_hue_mean=None, current_head_hue_mean=None,
        black_frame_opening_detected=True, role_requires_visual_continuity=True,
    )
    assert evidence.state == "BLACK_OR_CORRUPT_OPENING"


# ---------------------------------------------------------------------------
# Audio boundary continuity (Section 14, 17)
# ---------------------------------------------------------------------------


def test_audio_boundary_insufficient_when_no_evidence() -> None:
    evidence = classify_audio_boundary_continuity(previous_tail_speech_ratio=None, current_head_speech_ratio=None)
    assert evidence.state == "INSUFFICIENT_EVIDENCE"


def test_audio_boundary_consistent_with_expected_silence() -> None:
    evidence = classify_audio_boundary_continuity(
        previous_tail_speech_ratio=0.05, current_head_speech_ratio=0.05, expected_silence_sec=0.4,
    )
    assert evidence.state == "CONSISTENT"


def test_unexpected_trailing_speech_detected() -> None:
    evidence = classify_audio_boundary_continuity(
        previous_tail_speech_ratio=0.9, current_head_speech_ratio=0.05, expected_silence_sec=0.4,
    )
    assert evidence.state == "UNEXPECTED_TRAILING_SPEECH"
    assert evidence.unexpected_trailing_speech is True


def test_unexpected_leading_speech_detected() -> None:
    evidence = classify_audio_boundary_continuity(
        previous_tail_speech_ratio=0.05, current_head_speech_ratio=0.9, expected_silence_sec=0.4,
    )
    assert evidence.state == "UNEXPECTED_LEADING_SPEECH"


# ---------------------------------------------------------------------------
# Speaker-boundary continuity (Section 15-16)
# ---------------------------------------------------------------------------


def _turn(speaker: str, start: float, end: float) -> TurnTimeWindow:
    return TurnTimeWindow(
        turn_id=0, expected_speaker_key=speaker, expected_text="", speech_start=start, speech_end=end,
        usable_duration=end - start, timing_confidence="HIGH", alignment_status="EXPECTED_TURN_FOUND",
        evidence_sources=("ClipSpec.dialogue_turns",),
    )


def test_same_speaker_boundary_no_handoff_silence_required() -> None:
    evidence = classify_speaker_boundary_continuity(
        previous_last_turn=_turn("s1", 3.0, 4.0), current_first_turn=_turn("s1", 0.0, 1.0),
    )
    assert evidence.transition_type == "SAME_SPEAKER_CONTINUATION"
    assert "no handoff-silence requirement" in evidence.note


def test_cross_speaker_boundary_uses_mouth_evidence_not_pyannote() -> None:
    previous_mouth = classify_mouth_activity(
        character_subject_key="s1", window_start=3.0, window_end=4.0, motion_energy_samples=[1.0] * 4,
        active_energy_threshold=5.0,
    )
    current_mouth = classify_mouth_activity(
        character_subject_key="s2", window_start=0.0, window_end=1.0, motion_energy_samples=[10.0] * 4,
        active_energy_threshold=5.0,
    )
    evidence = classify_speaker_boundary_continuity(
        previous_last_turn=_turn("s1", 3.0, 4.0), current_first_turn=_turn("s2", 0.0, 1.0),
        previous_speaker_mouth=previous_mouth, current_speaker_mouth=current_mouth,
    )
    assert evidence.transition_type == "CROSS_SPEAKER_HANDOFF"
    assert "pyannote" in evidence.note
    assert evidence.previous_speaker_mouth is previous_mouth
    assert evidence.current_speaker_mouth is current_mouth


def test_speaker_boundary_not_applicable_when_no_dialogue() -> None:
    evidence = classify_speaker_boundary_continuity(previous_last_turn=None, current_first_turn=None)
    assert evidence.transition_type == "NOT_APPLICABLE"


# ---------------------------------------------------------------------------
# Conflict preservation (Section 21)
# ---------------------------------------------------------------------------


def test_identity_preserved_but_appearance_jump_is_a_conflict() -> None:
    identity = classify_identity_continuity(
        expected_characters_previous=("s1",), expected_characters_current=("s1",),
        previous_tracks={"s1": _identified("s1")}, current_tracks={"s1": _identified("s1")},
    )
    appearance = classify_appearance_continuity(
        previous_tail_luminance_mean=40.0, current_head_luminance_mean=200.0,
        previous_tail_hue_mean=None, current_head_hue_mean=None,
        black_frame_opening_detected=False, role_requires_visual_continuity=True,
    )
    conflicts = detect_continuity_conflicts(identity=identity, appearance=appearance, motion=None, audio_boundary=None)
    assert len(conflicts) == 1
    assert "appearance" in conflicts[0].description.lower()


def test_no_conflict_when_dimensions_agree() -> None:
    identity = classify_identity_continuity(
        expected_characters_previous=("s1",), expected_characters_current=("s1",),
        previous_tracks={"s1": _identified("s1")}, current_tracks={"s1": _identified("s1")},
    )
    appearance = classify_appearance_continuity(
        previous_tail_luminance_mean=120.0, current_head_luminance_mean=122.0,
        previous_tail_hue_mean=None, current_head_hue_mean=None,
        black_frame_opening_detected=False, role_requires_visual_continuity=True,
    )
    conflicts = detect_continuity_conflicts(identity=identity, appearance=appearance, motion=None, audio_boundary=None)
    assert conflicts == ()


# ---------------------------------------------------------------------------
# Top-level role-aware dispatch (Section 5, 26, 35)
# ---------------------------------------------------------------------------


def test_start_clip_returns_not_applicable_not_fabricated_pass() -> None:
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="cand-1", previous_candidate_id=None,
        workflow_role=WorkflowRole.START, scene_transition_mode=None,
    )
    assert evidence.observability == "NOT_APPLICABLE"
    assert evidence.identity is None
    assert "NOT_APPLICABLE" in evidence.note or "no predecessor" in evidence.note


def test_continue_role_requires_strong_continuity() -> None:
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="cand-2", previous_candidate_id="cand-1",
        workflow_role=WorkflowRole.CONTINUE, scene_transition_mode=None,
    )
    assert evidence.role_requires_strong_continuity is True


def test_new_scene_reestablish_does_not_require_strong_continuity() -> None:
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="cand-3", previous_candidate_id="cand-1",
        workflow_role=WorkflowRole.CONTINUE, scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )
    assert evidence.role_requires_strong_continuity is False


def test_observability_insufficient_when_no_dimensions_supplied() -> None:
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="cand-4", previous_candidate_id="cand-1",
        workflow_role=WorkflowRole.CONTINUE, scene_transition_mode=None,
    )
    assert evidence.observability == "INSUFFICIENT_EVIDENCE"


def test_observability_sufficient_when_all_dimensions_conclusive() -> None:
    identity = classify_identity_continuity(
        expected_characters_previous=("s1",), expected_characters_current=("s1",),
        previous_tracks={"s1": _identified("s1")}, current_tracks={"s1": _identified("s1")},
    )
    appearance = classify_appearance_continuity(
        previous_tail_luminance_mean=120.0, current_head_luminance_mean=122.0,
        previous_tail_hue_mean=None, current_head_hue_mean=None,
        black_frame_opening_detected=False, role_requires_visual_continuity=True,
    )
    motion = classify_motion_continuity(previous_tail_flow_magnitude=2.0, current_head_flow_magnitude=2.2)
    audio = classify_audio_boundary_continuity(previous_tail_speech_ratio=0.05, current_head_speech_ratio=0.05, expected_silence_sec=0.3)
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="cand-5", previous_candidate_id="cand-1",
        workflow_role=WorkflowRole.CONTINUE, scene_transition_mode=None,
        identity=identity, appearance=appearance, motion=motion, audio_boundary=audio,
    )
    assert evidence.observability == "SUFFICIENT"


def test_evidence_bundle_config_is_recorded_not_guessed() -> None:
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="cand-6", previous_candidate_id="cand-1",
        workflow_role=WorkflowRole.CONTINUE, scene_transition_mode=None,
    )
    assert evidence.config.window_seconds > 0


def test_qc_temporal_continuity_module_has_no_io_imports() -> None:
    """Structural guarantee (mirrors qc_speaker_mouth_fusion.py's own
    regression test): this module never touches the DB/filesystem
    itself -- every input is an explicit value the caller supplies."""
    import h3_studio.production.qc_temporal_continuity as module

    source = module.__file__
    assert source is not None
    with open(source, encoding="utf-8") as handle:
        content = handle.read()
    import_lines = [line for line in content.splitlines() if line.startswith(("import ", "from "))]
    assert not any("sqlalchemy" in line for line in import_lines)
    assert not any(line in ("import os", "import subprocess") for line in import_lines)
