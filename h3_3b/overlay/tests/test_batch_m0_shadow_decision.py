"""Batch M0 -- capability-aware shadow QC decision foundation regression
suite. Pure-Python (no cv2/llama_cpp/torch dependency).
"""

from __future__ import annotations

from pathlib import Path

import h3_studio.production.qc_shadow_decision as qc_shadow_decision_module
from h3_studio.domain.enums import WorkflowRole
from h3_studio.production.qc_semantic_evidence import VisualQualityEvidence
from h3_studio.production.qc_shadow_decision import (
    ALL_POLICY_DIMENSIONS,
    CURRENT_CAPABILITY_PROFILE,
    HARD_BLOCKER_ELIGIBLE_DIMENSIONS,
    CapabilityProfile,
    DimensionAssessment,
    ShadowConflict,
    assess_from_qc_evidence_status,
    assess_narrative,
    assess_semantic_visual,
    assess_speaker_mouth,
    assess_temporal_continuity,
    assess_visual_identity,
    assess_voice_identity,
    build_future_capability_profile_simulation,
    build_shadow_qc_decision,
    compute_shadow_evidence_fingerprint,
    detect_cross_dimension_conflicts,
)
from h3_studio.production.qc_speaker_mouth_fusion import (
    FaceTrackObservation,
    SpeakerMouthFusionEvidence,
    TurnTimeWindow,
    build_face_track_observation,
    build_speaker_mouth_fusion_evidence,
    classify_mouth_activity,
    evaluate_voice_reference_competition,
)
from h3_studio.production.qc_temporal_continuity import (
    build_temporal_continuity_evidence,
    classify_appearance_continuity,
    classify_motion_continuity,
    compute_temporal_window,
)

# ---------------------------------------------------------------------------
# Section 5: current capability profile is accurate + not silently upgraded.
# ---------------------------------------------------------------------------


def test_current_capability_profile_matches_frozen_conclusions() -> None:
    assert CURRENT_CAPABILITY_PROFILE.get("TECHNICAL_MEDIA") == "AVAILABLE"
    assert CURRENT_CAPABILITY_PROFILE.get("DIALOGUE_ALIGNMENT") == "AVAILABLE"
    assert CURRENT_CAPABILITY_PROFILE.get("VISUAL_IDENTITY") == "AVAILABLE"
    assert CURRENT_CAPABILITY_PROFILE.get("VOICE_IDENTITY") == "DIAGNOSTIC_ONLY"
    assert CURRENT_CAPABILITY_PROFILE.get("SPEAKER_MOUTH") == "AVAILABLE"
    assert CURRENT_CAPABILITY_PROFILE.get("TEMPORAL_CONTINUITY") == "AVAILABLE"
    assert CURRENT_CAPABILITY_PROFILE.get("SEMANTIC_VISUAL") == "PROVIDER_DEFERRED"
    assert CURRENT_CAPABILITY_PROFILE.get("NARRATIVE") == "PROVIDER_DEFERRED"


def test_hard_blocker_eligible_dimensions_exclude_diagnostic_and_deferred() -> None:
    assert "VOICE_IDENTITY" not in HARD_BLOCKER_ELIGIBLE_DIMENSIONS
    assert "SEMANTIC_VISUAL" not in HARD_BLOCKER_ELIGIBLE_DIMENSIONS
    assert "NARRATIVE" not in HARD_BLOCKER_ELIGIBLE_DIMENSIONS


def test_future_capability_simulation_does_not_mutate_current_profile() -> None:
    future = build_future_capability_profile_simulation()
    assert future.get("SEMANTIC_VISUAL") == "AVAILABLE"
    assert future.get("NARRATIVE") == "AVAILABLE"
    # The ACTIVE profile used by the rest of the module is untouched.
    assert CURRENT_CAPABILITY_PROFILE.get("SEMANTIC_VISUAL") == "PROVIDER_DEFERRED"
    assert CURRENT_CAPABILITY_PROFILE.get("NARRATIVE") == "PROVIDER_DEFERRED"


# ---------------------------------------------------------------------------
# Section 11, 33-35: SPEAKER_MOUTH -- wrong-mouth / multi-mouth blockers,
# listener warning cannot block, low coverage abstains.
# ---------------------------------------------------------------------------


def _turn() -> TurnTimeWindow:
    return TurnTimeWindow(
        turn_id=0, expected_speaker_key="s1", expected_text="hi", speech_start=0.0, speech_end=1.0,
        usable_duration=1.0, timing_confidence="HIGH", alignment_status="EXPECTED_TURN_FOUND",
        evidence_sources=("ClipSpec.dialogue_turns",),
    )


def _high_coverage_track(character: str, similarity: float = 0.8, frames: int = 8) -> FaceTrackObservation:
    return build_face_track_observation(character_subject_key=character, sampled_frames=frames, frame_similarities=[similarity] * frames)


def test_wrong_mouth_control_is_shadow_blocker() -> None:
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="s2",
        scores_by_speaker_key={"s1": 0.2, "s2": 0.7}, single_speaker_segment=True,
    )
    s1_track = _high_coverage_track("s1")
    s2_track = _high_coverage_track("s2")
    s1_mouth = classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=2.0, motion_energy_samples=[14.0] * 8, active_energy_threshold=7.0)
    s2_mouth = classify_mouth_activity(character_subject_key="s2", window_start=0.0, window_end=2.0, motion_energy_samples=[5.6] * 8, active_energy_threshold=7.0)
    fusion = build_speaker_mouth_fusion_evidence(
        turn=_turn(), voice=voice, expected_character_subject_key="s2",
        face_tracks=(s1_track, s2_track), expected_character_mouth=s2_mouth, listener_mouths=(s1_mouth,),
    )
    assessment = assess_speaker_mouth(fusion)
    assert assessment.status == "BLOCKING"
    assert "WRONG_CHARACTER_MOUTH" in assessment.reason_codes


def test_multiple_mouth_control_is_shadow_blocker() -> None:
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=1.2, expected_speaker_key="s1", scores_by_speaker_key={}, single_speaker_segment=False,
    )
    s1_track, s2_track = _high_coverage_track("s1"), _high_coverage_track("s2")
    s1_mouth = classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=1.2, motion_energy_samples=[10.0] * 8, active_energy_threshold=7.0)
    s2_mouth = classify_mouth_activity(character_subject_key="s2", window_start=0.0, window_end=1.2, motion_energy_samples=[9.0] * 8, active_energy_threshold=7.0)
    fusion = build_speaker_mouth_fusion_evidence(
        turn=_turn(), voice=voice, expected_character_subject_key="s1",
        face_tracks=(s1_track, s2_track), expected_character_mouth=s1_mouth, listener_mouths=(s2_mouth,),
    )
    assessment = assess_speaker_mouth(fusion)
    assert assessment.status == "BLOCKING"
    assert "MULTIPLE_SPEECHLIKE_MOUTHS" in assessment.reason_codes


def test_listener_mouth_warning_alone_is_not_a_blocker() -> None:
    """R3 found that LISTENER_SPEECHLIKE_MOUTH_ACTIVITY and
    WRONG_CHARACTER_MOUTH_ACTIVE always co-occur when actually produced by
    the real fusion builder (a listener is by definition a non-expected
    character), so this constructs the frozen evidence model directly to
    isolate the "listener warning present, wrong-character-mouth NOT
    present" state combination the policy layer must still refuse to block on."""
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=1.0, expected_speaker_key="s1", scores_by_speaker_key={"s1": 0.6}, single_speaker_segment=True,
    )
    s1_track, s2_track = _high_coverage_track("s1"), _high_coverage_track("s2")
    fusion = SpeakerMouthFusionEvidence(
        turn_id=0, expected_speaker_key="s1", voice=voice,
        visible_characters=("s1", "s2"), expected_character_visible=True,
        face_tracks=(s1_track, s2_track),
        expected_character_mouth_activity=None, listener_mouth_activity=(),
        simultaneously_active_mouth_count=1,
        states=("LISTENER_SPEECHLIKE_MOUTH_ACTIVITY",), conflicts=(), coverage=0.8, confidence=0.5,
    )
    assessment = assess_speaker_mouth(fusion)
    assert assessment.status != "BLOCKING"
    assert assessment.status == "WARNING"


def test_wrong_mouth_with_low_coverage_abstains_not_blocks() -> None:
    voice = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=2.0, expected_speaker_key="s2", scores_by_speaker_key={"s1": 0.2, "s2": 0.7}, single_speaker_segment=True,
    )
    low_coverage_s1 = build_face_track_observation(character_subject_key="s1", sampled_frames=8, frame_similarities=[0.8, None, None, None, None, None, None, None])
    low_coverage_s2 = build_face_track_observation(character_subject_key="s2", sampled_frames=8, frame_similarities=[0.8, None, None, None, None, None, None, None])
    s1_mouth = classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=2.0, motion_energy_samples=[14.0] + [None] * 7, active_energy_threshold=7.0)
    s2_mouth = classify_mouth_activity(character_subject_key="s2", window_start=0.0, window_end=2.0, motion_energy_samples=[5.6] + [None] * 7, active_energy_threshold=7.0)
    fusion = build_speaker_mouth_fusion_evidence(
        turn=_turn(), voice=voice, expected_character_subject_key="s2",
        face_tracks=(low_coverage_s1, low_coverage_s2), expected_character_mouth=s2_mouth, listener_mouths=(s1_mouth,),
    )
    assert fusion.coverage < 0.25
    assessment = assess_speaker_mouth(fusion)
    assert assessment.status == "INSUFFICIENT_EVIDENCE"


def test_speaker_mouth_none_evidence_is_deferred() -> None:
    assert assess_speaker_mouth(None).status == "PROVIDER_DEFERRED"


# ---------------------------------------------------------------------------
# Section 12, 33-35: VISUAL_IDENTITY.
# ---------------------------------------------------------------------------


def test_identity_pass_when_identified() -> None:
    track = _high_coverage_track("s1")
    assessment = assess_visual_identity(expected_track=track)
    assert assessment.status == "PASS"


def test_identity_mismatch_with_sufficient_coverage_blocks() -> None:
    ambiguous_track = build_face_track_observation(character_subject_key="s1", sampled_frames=8, frame_similarities=[0.3] * 8)
    assessment = assess_visual_identity(expected_track=ambiguous_track, mismatch_detected=True)
    assert assessment.status == "BLOCKING"
    assert "IDENTITY_MISMATCH" in assessment.reason_codes


def test_identity_mismatch_with_low_coverage_abstains() -> None:
    low_coverage_track = build_face_track_observation(character_subject_key="s1", sampled_frames=8, frame_similarities=[0.3, None, None, None, None, None, None, None])
    assessment = assess_visual_identity(expected_track=low_coverage_track, mismatch_detected=True)
    assert assessment.status == "INSUFFICIENT_EVIDENCE"


def test_identity_not_visible_is_insufficient_not_blocking() -> None:
    not_visible = build_face_track_observation(character_subject_key="s1", sampled_frames=8, frame_similarities=[None] * 8)
    assessment = assess_visual_identity(expected_track=not_visible)
    assert assessment.status == "INSUFFICIENT_EVIDENCE"


def test_low_face_coverage_is_insufficient_not_identity_blocker() -> None:
    low_coverage = build_face_track_observation(character_subject_key="s1", sampled_frames=8, frame_similarities=[0.9, None, None, None, None, None, None, None])
    assessment = assess_visual_identity(expected_track=low_coverage)
    assert assessment.status == "INSUFFICIENT_EVIDENCE"


# ---------------------------------------------------------------------------
# Section 13, 33-35: VOICE_IDENTITY diagnostic-only, never blocks.
# ---------------------------------------------------------------------------


def test_speechbrain_diagnostic_disagreement_cannot_block() -> None:
    competition = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=3.0, expected_speaker_key="s1", scores_by_speaker_key={"s1": 0.1, "s2": 0.6}, single_speaker_segment=True,
    )
    assessment = assess_voice_identity(competition)
    assert assessment.status != "BLOCKING"
    assert assessment.status == "WARNING"
    assert assessment.confidence == "LOW"


def test_voice_identity_none_is_deferred() -> None:
    assert assess_voice_identity(None).status == "PROVIDER_DEFERRED"


def test_voice_identity_low_duration_is_insufficient() -> None:
    competition = evaluate_voice_reference_competition(
        turn_id=0, usable_duration=0.4, expected_speaker_key="s1", scores_by_speaker_key={"s1": 0.5}, single_speaker_segment=True,
    )
    assessment = assess_voice_identity(competition)
    assert assessment.status == "INSUFFICIENT_EVIDENCE"


# ---------------------------------------------------------------------------
# Section 14, 33-35: TEMPORAL_CONTINUITY -- RAFT/appearance proxy cannot
# block alone; lineage invariant violation can.
# ---------------------------------------------------------------------------


def test_raft_large_discontinuity_alone_cannot_block() -> None:
    motion = classify_motion_continuity(previous_tail_flow_magnitude=1.0, current_head_flow_magnitude=10.0)
    tail = compute_temporal_window(edge="TAIL", source_duration_sec=4.0, fps=24.0)
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="c2", previous_candidate_id="c1", workflow_role=WorkflowRole.CONTINUE,
        scene_transition_mode=None, tail_window=tail, motion=motion,
    )
    assessment = assess_temporal_continuity(evidence)
    assert assessment.status != "BLOCKING"
    assert assessment.status == "WARNING"


def test_appearance_jump_proxy_alone_cannot_block() -> None:
    appearance = classify_appearance_continuity(
        previous_tail_luminance_mean=40.0, current_head_luminance_mean=200.0,
        previous_tail_hue_mean=None, current_head_hue_mean=None,
        black_frame_opening_detected=False, role_requires_visual_continuity=True,
    )
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="c2", previous_candidate_id="c1", workflow_role=WorkflowRole.CONTINUE,
        scene_transition_mode=None, appearance=appearance,
    )
    assessment = assess_temporal_continuity(evidence)
    assert assessment.status == "WARNING"


def test_rejected_predecessor_lineage_finding_is_a_qualified_blocker() -> None:
    assessment = assess_temporal_continuity(None, lineage_finding="REJECTED_PREDECESSOR_DETECTED")
    assert assessment.status == "BLOCKING"
    assert "CONTINUATION_SOURCE_INVARIANT_VIOLATION" in assessment.reason_codes


def test_start_clip_continuity_is_not_applicable() -> None:
    evidence = build_temporal_continuity_evidence(
        current_candidate_id="c1", previous_candidate_id=None, workflow_role=WorkflowRole.START, scene_transition_mode=None,
    )
    assessment = assess_temporal_continuity(evidence)
    assert assessment.status == "NOT_APPLICABLE"


# ---------------------------------------------------------------------------
# Section 15-16, 33-35: SEMANTIC_VISUAL / NARRATIVE stay deferred.
# ---------------------------------------------------------------------------


def test_ungrounded_vlm_cannot_pass_or_block() -> None:
    grounded_looking_evidence = VisualQualityEvidence(parse_status="STRUCTURED", grounding_state="GROUNDED", capability_status="AVAILABLE")
    assessment = assess_semantic_visual(grounded_looking_evidence)
    # Even a "GROUNDED"/"AVAILABLE"-tagged per-item result cannot escape
    # the CURRENT system-wide deferred capability profile.
    assert assessment.status == "PROVIDER_DEFERRED"
    assert assessment.status not in ("PASS", "BLOCKING")


def test_semantic_visual_none_is_deferred() -> None:
    assert assess_semantic_visual(None).status == "PROVIDER_DEFERRED"


def test_narrative_is_deferred() -> None:
    assessment = assess_narrative()
    assert assessment.status == "PROVIDER_DEFERRED"
    assert "NARRATIVE_DEFERRED" in assessment.reason_codes


def test_semantic_visual_available_under_future_profile_only_with_override() -> None:
    """Proves the code PATH for a future AVAILABLE capability exists and
    is reachable, without altering the current active profile."""
    future = build_future_capability_profile_simulation()
    module = qc_shadow_decision_module

    original = module.CURRENT_CAPABILITY_PROFILE
    try:
        module.CURRENT_CAPABILITY_PROFILE = future
        evidence = VisualQualityEvidence(parse_status="STRUCTURED", grounding_state="GROUNDED", capability_status="AVAILABLE")
        assessment = assess_semantic_visual(evidence)
        assert assessment.status == "PASS"
    finally:
        module.CURRENT_CAPABILITY_PROFILE = original
    # Confirm the real module-level constant was restored, not mutated.
    assert module.CURRENT_CAPABILITY_PROFILE.get("SEMANTIC_VISUAL") == "PROVIDER_DEFERRED"


# ---------------------------------------------------------------------------
# Section 9-10, 33-35: generic reuse for TECHNICAL_MEDIA/DIALOGUE_ALIGNMENT
# and diagnostic signals structurally cannot become hard blockers.
# ---------------------------------------------------------------------------


def test_technical_media_blocking_status_maps_through() -> None:
    assessment = assess_from_qc_evidence_status("TECHNICAL_MEDIA", qc_status="BLOCKING", coverage=1.0)
    assert assessment.status == "BLOCKING"
    assert "TECHNICAL_MEDIA_CORRUPT" in assessment.reason_codes


def test_dialogue_alignment_blocking_status_maps_through() -> None:
    assessment = assess_from_qc_evidence_status("DIALOGUE_ALIGNMENT", qc_status="BLOCKING", coverage=1.0)
    assert assessment.status == "BLOCKING"


def test_voice_identity_dimension_cannot_be_promoted_to_blocking_even_via_generic_mapper() -> None:
    """Structural safety net: even if a caller mistakenly routed a
    "BLOCKING" QCEvidenceStatus through the generic mapper for a
    diagnostic-only dimension, it must downgrade, never block."""
    assessment = assess_from_qc_evidence_status("VOICE_IDENTITY", qc_status="BLOCKING")
    assert assessment.status != "BLOCKING"


def test_provider_error_maps_distinctly_from_blocking() -> None:
    assessment = assess_from_qc_evidence_status("TECHNICAL_MEDIA", qc_status="UNAVAILABLE")
    assert assessment.status == "PROVIDER_ERROR"


def test_insufficient_maps_distinctly_from_blocking() -> None:
    assessment = assess_from_qc_evidence_status("DIALOGUE_ALIGNMENT", qc_status="INSUFFICIENT_EVIDENCE")
    assert assessment.status == "INSUFFICIENT_EVIDENCE"


def test_not_run_maps_to_provider_deferred() -> None:
    assessment = assess_from_qc_evidence_status("TECHNICAL_MEDIA", qc_status="NOT_RUN")
    assert assessment.status == "PROVIDER_DEFERRED"


# ---------------------------------------------------------------------------
# Section 20-24, 27, 29: ShadowQCDecision assembly, idempotency, fingerprint.
# ---------------------------------------------------------------------------


def _all_pass_dimensions() -> tuple[DimensionAssessment, ...]:
    return (
        assess_from_qc_evidence_status("TECHNICAL_MEDIA", qc_status="PASS", coverage=1.0),
        assess_from_qc_evidence_status("DIALOGUE_ALIGNMENT", qc_status="PASS", coverage=1.0),
        assess_visual_identity(expected_track=_high_coverage_track("s1")),
        assess_voice_identity(evaluate_voice_reference_competition(
            turn_id=0, usable_duration=3.0, expected_speaker_key="s1", scores_by_speaker_key={"s1": 0.7}, single_speaker_segment=True,
        )),
        assess_speaker_mouth(build_speaker_mouth_fusion_evidence(
            turn=_turn(),
            voice=evaluate_voice_reference_competition(turn_id=0, usable_duration=2.0, expected_speaker_key="s1", scores_by_speaker_key={"s1": 0.7}, single_speaker_segment=True),
            expected_character_subject_key="s1", face_tracks=(_high_coverage_track("s1"),),
            expected_character_mouth=classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=2.0, motion_energy_samples=[10.0] * 8, active_energy_threshold=5.0),
            listener_mouths=(),
        )),
        assess_temporal_continuity(build_temporal_continuity_evidence(
            current_candidate_id="c2", previous_candidate_id="c1", workflow_role=WorkflowRole.CONTINUE, scene_transition_mode=None,
            appearance=classify_appearance_continuity(
                previous_tail_luminance_mean=100.0, current_head_luminance_mean=102.0, previous_tail_hue_mean=None, current_head_hue_mean=None,
                black_frame_opening_detected=False, role_requires_visual_continuity=True,
            ),
        )),
        assess_semantic_visual(None),
        assess_narrative(),
    )


def test_approved_like_fixture_is_shadow_pass_eligible_but_still_needs_human_review() -> None:
    dimensions = _all_pass_dimensions()
    decision = build_shadow_qc_decision(candidate_id="cand-1", dimensions=dimensions, evidence_fingerprint="fp-1")
    assert decision.overall_shadow_recommendation == "SHADOW_PASS_ELIGIBLE"
    assert decision.human_review_required is True
    assert decision.autonomous_eligible is False
    assert "SEMANTIC_VISUAL" in decision.deferred_dimensions
    assert "NARRATIVE" in decision.deferred_dimensions


def test_wrong_mouth_fixture_is_shadow_defect_detected_with_no_mutation_semantics() -> None:
    voice = evaluate_voice_reference_competition(turn_id=0, usable_duration=2.0, expected_speaker_key="s2", scores_by_speaker_key={"s1": 0.2, "s2": 0.7}, single_speaker_segment=True)
    fusion = build_speaker_mouth_fusion_evidence(
        turn=_turn(), voice=voice, expected_character_subject_key="s2",
        face_tracks=(_high_coverage_track("s1"), _high_coverage_track("s2")),
        expected_character_mouth=classify_mouth_activity(character_subject_key="s2", window_start=0.0, window_end=2.0, motion_energy_samples=[5.0] * 8, active_energy_threshold=7.0),
        listener_mouths=(classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=2.0, motion_energy_samples=[14.0] * 8, active_energy_threshold=7.0),),
    )
    dimensions = (assess_speaker_mouth(fusion), assess_semantic_visual(None), assess_narrative())
    decision = build_shadow_qc_decision(candidate_id="cand-2", dimensions=dimensions, evidence_fingerprint="fp-2")
    assert decision.overall_shadow_recommendation == "SHADOW_DEFECT_DETECTED"
    assert "WRONG_CHARACTER_MOUTH" in decision.hard_blockers
    # ShadowQCDecision has no field/side-effect capable of mutating
    # production state -- this is a structural, not just behavioral, guarantee.
    assert not hasattr(decision, "candidate_status")
    assert not hasattr(decision, "canonical_candidate_id")


def test_provider_error_is_not_a_candidate_defect() -> None:
    dimensions = (
        assess_from_qc_evidence_status("TECHNICAL_MEDIA", qc_status="UNAVAILABLE"),
        assess_semantic_visual(None), assess_narrative(),
    )
    decision = build_shadow_qc_decision(candidate_id="cand-3", dimensions=dimensions, evidence_fingerprint="fp-3")
    assert decision.overall_shadow_recommendation == "SHADOW_PROVIDER_FAILURE"
    assert decision.hard_blockers == ()


def test_multiple_blockers_are_all_preserved() -> None:
    fusion = build_speaker_mouth_fusion_evidence(
        turn=_turn(),
        voice=evaluate_voice_reference_competition(turn_id=0, usable_duration=2.0, expected_speaker_key="s2", scores_by_speaker_key={"s1": 0.2, "s2": 0.7}, single_speaker_segment=True),
        expected_character_subject_key="s2", face_tracks=(_high_coverage_track("s1"), _high_coverage_track("s2")),
        expected_character_mouth=classify_mouth_activity(character_subject_key="s2", window_start=0.0, window_end=2.0, motion_energy_samples=[5.0] * 8, active_energy_threshold=7.0),
        listener_mouths=(classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=2.0, motion_energy_samples=[14.0] * 8, active_energy_threshold=7.0),),
    )
    dimensions = (
        assess_speaker_mouth(fusion),
        assess_from_qc_evidence_status("TECHNICAL_MEDIA", qc_status="BLOCKING"),
    )
    decision = build_shadow_qc_decision(candidate_id="cand-4", dimensions=dimensions, evidence_fingerprint="fp-4")
    assert len(decision.hard_blockers) >= 2
    assert "WRONG_CHARACTER_MOUTH" in decision.hard_blockers
    assert "TECHNICAL_MEDIA_CORRUPT" in decision.hard_blockers


def test_conflicts_preserved_and_drive_human_review_recommendation() -> None:
    voice_assessment = assess_voice_identity(evaluate_voice_reference_competition(
        turn_id=0, usable_duration=3.0, expected_speaker_key="s1", scores_by_speaker_key={"s1": 0.1, "s2": 0.6}, single_speaker_segment=True,
    ))
    mouth_assessment = assess_speaker_mouth(build_speaker_mouth_fusion_evidence(
        turn=_turn(),
        voice=evaluate_voice_reference_competition(turn_id=0, usable_duration=2.0, expected_speaker_key="s1", scores_by_speaker_key={"s1": 0.7}, single_speaker_segment=True),
        expected_character_subject_key="s1", face_tracks=(_high_coverage_track("s1"),),
        expected_character_mouth=classify_mouth_activity(character_subject_key="s1", window_start=0.0, window_end=2.0, motion_energy_samples=[10.0] * 8, active_energy_threshold=5.0),
        listener_mouths=(),
    ))
    conflicts = detect_cross_dimension_conflicts((voice_assessment, mouth_assessment))
    assert len(conflicts) == 1
    assert isinstance(conflicts[0], ShadowConflict)
    decision = build_shadow_qc_decision(candidate_id="cand-5", dimensions=(voice_assessment, mouth_assessment), evidence_fingerprint="fp-5")
    assert decision.conflicts != ()
    assert decision.overall_shadow_recommendation == "SHADOW_HUMAN_REVIEW_REQUIRED"


def test_insufficient_evidence_distinct_from_defect() -> None:
    low_coverage_track = build_face_track_observation(character_subject_key="s1", sampled_frames=8, frame_similarities=[0.9, None, None, None, None, None, None, None])
    decision = build_shadow_qc_decision(
        candidate_id="cand-6", dimensions=(assess_visual_identity(expected_track=low_coverage_track),), evidence_fingerprint="fp-6",
    )
    assert decision.overall_shadow_recommendation == "SHADOW_INSUFFICIENT_EVIDENCE"
    assert decision.hard_blockers == ()


def test_policy_version_and_fingerprint_recorded() -> None:
    decision = build_shadow_qc_decision(candidate_id="cand-7", dimensions=_all_pass_dimensions(), evidence_fingerprint="fp-7")
    assert decision.policy_version
    assert decision.evidence_fingerprint == "fp-7"
    assert decision.capability_profile_version


def test_shadow_decision_idempotent() -> None:
    dims = _all_pass_dimensions()
    d1 = build_shadow_qc_decision(candidate_id="cand-8", dimensions=dims, evidence_fingerprint="fp-8")
    d2 = build_shadow_qc_decision(candidate_id="cand-8", dimensions=dims, evidence_fingerprint="fp-8")
    assert d1.overall_shadow_recommendation == d2.overall_shadow_recommendation
    assert d1.hard_blockers == d2.hard_blockers
    assert d1.warnings == d2.warnings
    assert d1.human_review_required == d2.human_review_required
    assert d1.autonomous_eligible == d2.autonomous_eligible
    assert d1.rationale_codes == d2.rationale_codes


def test_evidence_fingerprint_deterministic_and_stale_detectable() -> None:
    fp1 = compute_shadow_evidence_fingerprint(
        candidate_artifact_fingerprint="abc", previous_canonical_fingerprint="def",
        dimension_fingerprints={"SPEAKER_MOUTH": "v1"}, policy_version="m0-v1", capability_profile_version="m0-current-v1",
    )
    fp2 = compute_shadow_evidence_fingerprint(
        candidate_artifact_fingerprint="abc", previous_canonical_fingerprint="def",
        dimension_fingerprints={"SPEAKER_MOUTH": "v1"}, policy_version="m0-v1", capability_profile_version="m0-current-v1",
    )
    fp3 = compute_shadow_evidence_fingerprint(
        candidate_artifact_fingerprint="abc-CHANGED", previous_canonical_fingerprint="def",
        dimension_fingerprints={"SPEAKER_MOUTH": "v1"}, policy_version="m0-v1", capability_profile_version="m0-current-v1",
    )
    assert fp1 == fp2
    assert fp1 != fp3


def test_no_candidate_or_canonical_mutation_fields_exist_anywhere() -> None:
    """Structural guarantee (Section 2, 32): scan the module source for
    any write-capable pattern that could mutate production state."""
    module = qc_shadow_decision_module
    assert module.__file__ is not None
    content = Path(module.__file__).read_text(encoding="utf-8")
    assert "session.commit" not in content
    assert "session.add(" not in content
    assert "candidate.status =" not in content
    assert "clip.status =" not in content
    assert "canonical_candidate_id =" not in content
    assert "import sqlalchemy" not in content.lower()
    assert "from h3_studio.models" not in content


def test_no_retry_or_render_creation_capability() -> None:
    module = qc_shadow_decision_module
    assert module.__file__ is not None
    content = Path(module.__file__).read_text(encoding="utf-8")
    assert "RenderJob(" not in content
    assert "PipelineRun(" not in content
    assert "enqueue" not in content.lower()
    assert "subprocess" not in content.lower()


def test_all_policy_dimensions_covers_the_required_eight() -> None:
    assert set(ALL_POLICY_DIMENSIONS) == {
        "TECHNICAL_MEDIA", "DIALOGUE_ALIGNMENT", "VISUAL_IDENTITY", "VOICE_IDENTITY",
        "SPEAKER_MOUTH", "TEMPORAL_CONTINUITY", "SEMANTIC_VISUAL", "NARRATIVE",
    }


def test_capability_profile_is_typed_and_rejects_unknown_dimension_gracefully() -> None:
    profile = CapabilityProfile(profile_version="x", capabilities={})
    assert profile.get("TECHNICAL_MEDIA") == "NOT_APPLICABLE"
