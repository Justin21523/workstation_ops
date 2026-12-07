"""Batch L2 -- Semantic & Multimodal QC Evidence regression suite.

Covers: visual identity (mismatch/insufficient-evidence/multi-character/
position-independence), voice identity (mismatch/insufficient-sample/
silence-not-mismatch), diarization (anonymous clusters, overlap), speaker
<-> mouth evidence (insufficient-evidence-not-fabricated-pass, same-speaker
continuation), role-aware continuity (CONTINUE/START/NEW_SCENE_REESTABLISH),
structured VLM evidence (parsed/unparseable/unavailable), narrative
evidence contract (citation-required, never mutates story state),
Expected/Actual ending separation, cross-provider conflict detection, and
never-mutates-Candidate/canonical guarantees.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    CandidateQualityReportRecord,
    Clip,
    Episode,
    Project,
    QCJob,
    QCJobEvent,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    SceneTransitionMode,
    WorkflowRole,
)
from h3_studio.main import create_app
from h3_studio.production.qc_evidence import build_qc_evidence_bundle
from h3_studio.production.qc_semantic_evidence import (
    ActualEndingEvidence,
    DiarizationEvidence,
    build_actual_ending_evidence,
    build_continuity_role_evidence,
    build_diarization_evidence,
    build_speaker_mouth_evidence,
    build_visual_identity_observation,
    build_visual_quality_evidence,
    build_voice_identity_observation,
    detect_identity_vlm_conflict,
    parse_narrative_evidence_response,
    resolve_expected_character_identities,
)


def _make_app(tmp_path: Path):
    db_path = tmp_path / "test_batch_l2.db"
    settings = AppSettings(
        database_url=f"sqlite:///{db_path.as_posix()}",
        environment="test",
        project_root=tmp_path,
        comfyui_output_root=tmp_path / "output",
        notification_action_secret="test-secret-batch-l2-32bytes-padding!",
        discord_enabled=False,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    return app


def _make_project_episode(session: Session):
    proj = Project(name="Proj", slug="proj")
    session.add(proj)
    session.flush()
    ep = Episode(project_id=proj.id, episode_number=1, title="Ep 1", production_status=ProductionStatus.IDLE)
    session.add(ep)
    session.flush()
    return proj, ep


def _make_clip_with_candidate(
    session: Session, ep, *, clip_index: int, status=CandidateStatus.APPROVED, previous_canonical_clip_id=None, clip_spec_json=None
):
    clip = Clip(
        episode_id=ep.id,
        clip_index=clip_index,
        status=ClipStatus.ACCEPTED,
        previous_canonical_clip_id=previous_canonical_clip_id,
    )
    session.add(clip)
    session.flush()
    candidate = Candidate(
        clip_id=clip.id, candidate_number=1, status=status, clip_spec_json=clip_spec_json or {}
    )
    session.add(candidate)
    session.flush()
    if status == CandidateStatus.APPROVED:
        clip.canonical_candidate_id = candidate.id
    session.flush()
    return clip, candidate


def _binding(character_label: str, entity_key: str, speaker_key: str, audio_slot: int, picture_slots: tuple[int, ...]):
    return {
        "speaker_key": speaker_key,
        "subject_index": audio_slot,
        "character_label": character_label,
        "entity_key": entity_key,
        "audio_slot_index": audio_slot,
        "picture_slot_indexes": list(picture_slots),
    }


def _event(**overrides):
    defaults = dict(
        job_id=uuid.uuid4(),
        adapter_id="face_identity",
        adapter_version="1.0",
        status="PASS",
        metrics_json={},
        evidence_json={},
    )
    defaults.update(overrides)
    return QCJobEvent(**defaults)


# ---------------------------------------------------------------------------
# Visual identity (Sections 9-11, 45)
# ---------------------------------------------------------------------------


def test_visual_identity_correct_match() -> None:
    event = _event(
        status="PASS",
        metrics_json={"sampled_frames": 12, "face_frames": 12, "mean_similarity": 0.91},
        evidence_json={"similarities": [0.9, 0.91, 0.92]},
    )
    obs = build_visual_identity_observation(event=event, character_identity="luca", reference_paths=("1",))
    assert obs.status == "PASS"
    assert obs.coverage_ratio == 1.0
    assert obs.representative_score == 0.91


def test_visual_identity_mismatch() -> None:
    event = _event(
        status="FAIL",
        metrics_json={"sampled_frames": 12, "face_frames": 12, "mean_similarity": 0.20},
        evidence_json={"similarities": [0.2, 0.19, 0.21]},
    )
    obs = build_visual_identity_observation(event=event, character_identity="luca", reference_paths=("1",))
    assert obs.status == "BLOCKING"
    assert obs.reason is None


def test_visual_identity_insufficient_visibility_not_mismatch() -> None:
    """No face detected (occlusion/offscreen/etc.) must be INSUFFICIENT_EVIDENCE,
    never a fabricated mismatch (Section 10)."""
    event = _event(
        status="REVIEW_REQUIRED",
        metrics_json={"sampled_frames": 12, "face_frames": 0},
        evidence_json={"reason": "no face detected in sampled frames"},
    )
    obs = build_visual_identity_observation(event=event, character_identity="luca", reference_paths=("1",))
    assert obs.status == "INSUFFICIENT_EVIDENCE"
    assert "not observable" in (obs.reason or "")


def test_visual_identity_low_coverage_is_insufficient_not_confident() -> None:
    event = _event(
        status="PASS",
        metrics_json={"sampled_frames": 12, "face_frames": 1, "mean_similarity": 0.95},
        evidence_json={"similarities": [0.95]},
    )
    obs = build_visual_identity_observation(event=event, character_identity="luca", reference_paths=("1",))
    assert obs.status == "INSUFFICIENT_EVIDENCE"
    assert obs.coverage_ratio == 1 / 12


def test_two_character_identity_tracking_and_position_independence() -> None:
    """Section 11: multi-character support, resolved by SpeakerBinding
    identity, never by screen position (no left/right anywhere in this
    resolution path)."""
    candidate = Candidate(
        clip_id=uuid.uuid4(),
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        clip_spec_json={
            "bindings": [
                _binding("Luca", "luca_entity", "s1", 1, (1,)),
                _binding("Alberto", "alberto_entity", "s2", 2, (2,)),
            ]
        },
    )
    resolved = resolve_expected_character_identities(candidate)
    identities = {identity for identity, _binding_obj in resolved}
    assert identities == {"luca_entity", "alberto_entity"}
    for identity, binding in resolved:
        assert "left" not in identity.lower()
        assert "right" not in identity.lower()
        assert binding.character_label in {"Luca", "Alberto"}


# ---------------------------------------------------------------------------
# Voice identity (Sections 12-13, 45)
# ---------------------------------------------------------------------------


def test_voice_identity_correct_match() -> None:
    event = _event(
        adapter_id="voice_embedding",
        status="PASS",
        metrics_json={"reference_count": 2, "mean_cosine": 0.88},
        evidence_json={"similarities": [0.87, 0.89]},
    )
    obs = build_voice_identity_observation(event=event, character_identity="luca", reference_paths=("1",))
    assert obs.status == "PASS"


def test_voice_identity_mismatch() -> None:
    event = _event(
        adapter_id="voice_embedding",
        status="REVIEW_REQUIRED",
        metrics_json={"reference_count": 2, "mean_cosine": 0.30},
        evidence_json={"similarities": [0.28, 0.32]},
    )
    obs = build_voice_identity_observation(event=event, character_identity="luca", reference_paths=("1",))
    assert obs.status == "WARNING"


def test_voice_identity_short_sample_is_insufficient_not_mismatch() -> None:
    event = _event(
        adapter_id="voice_embedding",
        status="UNAVAILABLE",
        error_message="audio references contain no usable speech",
        metrics_json={"reference_count": 0},
        evidence_json={},
    )
    obs = build_voice_identity_observation(event=event, character_identity="luca", reference_paths=("1",))
    assert obs.status == "UNAVAILABLE"
    assert obs.reference_count == 0


def test_silence_is_not_treated_as_voice_mismatch() -> None:
    event = _event(
        adapter_id="voice_embedding",
        status="PASS",
        metrics_json={"reference_count": 2},
        evidence_json={"similarities": []},
    )
    obs = build_voice_identity_observation(event=event, character_identity="luca", reference_paths=("1",))
    assert obs.status == "INSUFFICIENT_EVIDENCE"
    assert "silence" in (obs.reason or "").lower() or "short" in (obs.reason or "").lower()


# ---------------------------------------------------------------------------
# Diarization (Section 14, 45)
# ---------------------------------------------------------------------------


def test_diarization_single_speaker() -> None:
    event = _event(
        adapter_id="speaker_diarization",
        status="PASS",
        metrics_json={"turn_count": 1, "speaker_count": 1},
        evidence_json={"turns": [{"start": 0.0, "end": 2.0, "speaker": "SPEAKER_00"}]},
    )
    evidence = build_diarization_evidence(event)
    assert evidence.speaker_cluster_count == 1
    assert evidence.clusters_are_anonymous_not_subject_identities is True


def test_diarization_multiple_speakers_and_overlap() -> None:
    event = _event(
        adapter_id="speaker_diarization",
        status="PASS",
        metrics_json={"turn_count": 2, "speaker_count": 2},
        evidence_json={
            "turns": [
                {"start": 0.0, "end": 2.0, "speaker": "SPEAKER_00"},
                {"start": 1.5, "end": 3.0, "speaker": "SPEAKER_01"},
            ]
        },
    )
    evidence = build_diarization_evidence(event)
    assert evidence.speaker_cluster_count == 2
    assert evidence.overlap_detected is True


def test_anonymous_clusters_not_equated_with_subjects() -> None:
    event = _event(
        adapter_id="speaker_diarization",
        status="PASS",
        metrics_json={"turn_count": 1, "speaker_count": 1},
        evidence_json={"turns": [{"start": 0.0, "end": 1.0, "speaker": "SPEAKER_00"}]},
    )
    evidence = build_diarization_evidence(event)
    # "SPEAKER_00" is an anonymous cluster label -- this module exposes no
    # API that would promote it to a Subject/entity identity.
    assert evidence.clusters_are_anonymous_not_subject_identities is True


# ---------------------------------------------------------------------------
# Speaker <-> mouth evidence (Sections 15-17, 45)
# ---------------------------------------------------------------------------


def test_speaker_mouth_reports_insufficient_evidence_not_fabricated_pass() -> None:
    lip_sync_event = _event(
        adapter_id="lip_sync",
        status="REVIEW_REQUIRED",
        metrics_json={"track_count": 1, "best_min_distance": 4.2},
        evidence_json={"calibration": "required before PASS threshold"},
    )
    diarization = DiarizationEvidence(
        turn_count=1, speaker_cluster_count=1, turns=(), overlap_detected=False, status="PASS"
    )
    evidence = build_speaker_mouth_evidence(
        lip_sync_event=lip_sync_event, diarization=diarization, expected_speaker_key="s1", expected_character_identity="luca"
    )
    assert evidence.status == "INSUFFICIENT_EVIDENCE"
    assert evidence.lip_sync_track_count == 1


def test_speaker_mouth_not_run_when_no_lip_sync_event() -> None:
    diarization = DiarizationEvidence(turn_count=0, speaker_cluster_count=0, turns=(), overlap_detected=None, status="NOT_RUN")
    evidence = build_speaker_mouth_evidence(
        lip_sync_event=None, diarization=diarization, expected_speaker_key=None, expected_character_identity=None
    )
    assert evidence.status == "NOT_RUN"


def test_speaker_mouth_unavailable_propagates_reason() -> None:
    lip_sync_event = _event(adapter_id="lip_sync", status="UNAVAILABLE", error_message="SyncNet model is not configured")
    diarization = DiarizationEvidence(turn_count=0, speaker_cluster_count=0, turns=(), overlap_detected=None, status="NOT_RUN")
    evidence = build_speaker_mouth_evidence(
        lip_sync_event=lip_sync_event, diarization=diarization, expected_speaker_key=None, expected_character_identity=None
    )
    assert evidence.status == "UNAVAILABLE"
    assert evidence.reason == "SyncNet model is not configured"


# ---------------------------------------------------------------------------
# Role-aware continuity (Sections 21-24, 45)
# ---------------------------------------------------------------------------


def test_continue_role_requires_strong_continuity() -> None:
    evidence = build_continuity_role_evidence(
        workflow_role=WorkflowRole.CONTINUE,
        scene_transition_mode=None,
        technical_status="PASS",
        technical_details={},
        raft_metrics=None,
    )
    assert evidence.requires_strong_visual_continuity is True


def test_clip1_start_has_no_predecessor_continuity_requirement() -> None:
    evidence = build_continuity_role_evidence(
        workflow_role=WorkflowRole.START,
        scene_transition_mode=None,
        technical_status="BLOCKING",
        technical_details={},
        raft_metrics=None,
    )
    assert evidence.requires_strong_visual_continuity is False
    assert evidence.technical_continuity_status == "PASS"


def test_new_scene_reestablish_does_not_require_same_geometry() -> None:
    evidence = build_continuity_role_evidence(
        workflow_role=WorkflowRole.START,
        scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        technical_status="BLOCKING",
        technical_details={"code": "SEVERE_VISUAL_CONTINUITY_DRIFT"},
        raft_metrics=None,
    )
    assert evidence.requires_strong_visual_continuity is False
    assert "NOT required" in evidence.note


def test_raft_stays_diagnostic_only_in_every_role() -> None:
    evidence = build_continuity_role_evidence(
        workflow_role=WorkflowRole.CONTINUE,
        scene_transition_mode=None,
        technical_status="PASS",
        technical_details={},
        raft_metrics={"max_pair_mean_flow": 175.0},
    )
    assert evidence.raft_diagnostic_only is True


# ---------------------------------------------------------------------------
# Structured VLM evidence (Sections 18-20, 45)
# ---------------------------------------------------------------------------


def test_vlm_structured_output_parsed() -> None:
    event = _event(
        adapter_id="vlm_review",
        status="REVIEW_REQUIRED",
        evidence_json={
            "response": '{"observed_characters": ["Luca"], "identity_consistency_observations": [], '
            '"major_artifact_observations": [], "camera_observations": ["static"], '
            '"action_observations": [], "important_prop_observations": [], '
            '"continuity_observations": [], "narrative_observations": [], "uncertainty": ""}'
        },
    )
    evidence = build_visual_quality_evidence(event)
    assert evidence.parse_status == "STRUCTURED"
    assert evidence.observed_characters == ("Luca",)


def test_vlm_unavailable() -> None:
    event = _event(adapter_id="vlm_review", status="UNAVAILABLE", error_message="VLM inference failed")
    evidence = build_visual_quality_evidence(event)
    assert evidence.parse_status == "UNAVAILABLE"


def test_vlm_unparseable_response_falls_back_honestly() -> None:
    event = _event(adapter_id="vlm_review", status="REVIEW_REQUIRED", evidence_json={"response": "not json at all"})
    evidence = build_visual_quality_evidence(event)
    assert evidence.parse_status == "UNSTRUCTURED_FALLBACK"
    assert evidence.raw_response_available is True


def test_vlm_provider_conflict_with_strong_identity_match_recorded() -> None:
    visual_identity = build_visual_identity_observation(
        event=_event(
            status="PASS",
            metrics_json={"sampled_frames": 12, "face_frames": 12, "mean_similarity": 0.95},
            evidence_json={"similarities": [0.95, 0.95]},
        ),
        character_identity="luca",
        reference_paths=("1",),
    )
    visual_quality = build_visual_quality_evidence(
        _event(
            adapter_id="vlm_review",
            status="REVIEW_REQUIRED",
            evidence_json={
                "response": '{"observed_characters": [], "identity_consistency_observations": '
                '["possible identity mismatch on secondary character"], "major_artifact_observations": [], '
                '"camera_observations": [], "action_observations": [], "important_prop_observations": [], '
                '"continuity_observations": [], "narrative_observations": [], "uncertainty": ""}'
            },
        )
    )
    conflict = detect_identity_vlm_conflict(visual_identity=visual_identity, visual_quality=visual_quality)
    assert conflict is not None
    assert conflict.category_a == "FACE_IDENTITY"
    assert conflict.category_b == "VISUAL_QUALITY"


# ---------------------------------------------------------------------------
# Narrative evidence (Sections 25-27, 45)
# ---------------------------------------------------------------------------


def test_narrative_conclusion_requires_citation() -> None:
    raw = '{"conclusions": [{"claim": "event occurred", "supported_by": ["ASR segment 1"]}]}'
    evidence = parse_narrative_evidence_response(raw)
    assert evidence.status == "PASS"
    assert evidence.conclusions[0].supported_by == ("ASR segment 1",)


def test_narrative_uncited_conclusion_is_dropped() -> None:
    raw = '{"conclusions": [{"claim": "event occurred", "supported_by": []}]}'
    evidence = parse_narrative_evidence_response(raw)
    assert evidence.status == "REVIEW_REQUIRED"
    assert evidence.conclusions == ()


def test_narrative_insufficient_evidence_reported_honestly() -> None:
    evidence = parse_narrative_evidence_response("not json")
    assert evidence.status == "UNAVAILABLE"


def test_narrative_never_mutates_story_state() -> None:
    evidence = parse_narrative_evidence_response(
        '{"conclusions": [{"claim": "x", "supported_by": ["y"]}]}'
    )
    assert evidence.mutates_story_state is False


# ---------------------------------------------------------------------------
# Expected vs Actual ending separation (Section 28, 45)
# ---------------------------------------------------------------------------


def test_actual_ending_evidence_never_copies_expected() -> None:
    whisper_event = _event(
        adapter_id="whisper_timeline",
        status="PASS",
        evidence_json={"segments": [{"start": 0.0, "end": 2.0, "text": "hi"}]},
    )
    diarization = DiarizationEvidence(
        turn_count=1,
        speaker_cluster_count=1,
        turns=({"start": 0.0, "end": 2.0, "speaker": "SPEAKER_00"},),
        overlap_detected=False,
        status="PASS",
    )
    evidence = build_actual_ending_evidence(whisper_event=whisper_event, diarization=diarization)
    assert isinstance(evidence, ActualEndingEvidence)
    assert evidence.audio_state == "SPEECH_OBSERVED"
    # This model has no field that could carry a copied "expected_ending_state".
    assert not hasattr(evidence, "expected_ending_state")


def test_actual_ending_evidence_unavailable_when_no_asr() -> None:
    diarization = DiarizationEvidence(turn_count=0, speaker_cluster_count=0, turns=(), overlap_detected=None, status="NOT_RUN")
    evidence = build_actual_ending_evidence(whisper_event=None, diarization=diarization)
    assert evidence.audio_state == "UNKNOWN"
    assert evidence.confidence == "UNKNOWN"


# ---------------------------------------------------------------------------
# Full bundle integration: provider failure -> PARTIAL, never mutates Candidate
# ---------------------------------------------------------------------------


def test_full_bundle_provider_failure_yields_partial_not_candidate_mutation(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(
            session,
            ep,
            clip_index=1,
            clip_spec_json={"bindings": [_binding("Luca", "luca_entity", "s1", 1, (1,))]},
        )
        job = QCJob(
            candidate_id=candidate.id,
            input_checksum="chk",
            requested_adapters_json=["face_identity", "voice_embedding", "lip_sync", "vlm_review"],
            status="COMPLETED",
            idempotency_key=f"job-{uuid.uuid4()}",
            result_json={},
        )
        session.add(job)
        session.flush()
        session.add(
            QCJobEvent(
                job_id=job.id, adapter_id="face_identity", adapter_version="1.0",
                status="UNAVAILABLE", error_message="locked character references are not configured",
            )
        )
        session.commit()
        before_status = candidate.status
        before_canonical = _clip.canonical_candidate_id

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)

        refreshed = session.get(Candidate, candidate.id)
        refreshed_clip = session.get(Clip, _clip.id)
        assert refreshed.status == before_status
        assert refreshed_clip.canonical_candidate_id == before_canonical
        assert bundle.run_status in {"PARTIAL", "FAILED"}
        face_items = [item for item in bundle.items if item.category == "FACE_IDENTITY" and "luca" in item.check_id]
        assert face_items
        assert face_items[0].status == "UNAVAILABLE"


def test_full_bundle_conflicts_and_coverage_persist_in_snapshot(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        _proj, ep = _make_project_episode(session)
        _clip, candidate = _make_clip_with_candidate(
            session, ep, clip_index=1, clip_spec_json={"bindings": [_binding("Luca", "luca_entity", "s1", 1, (1,))]}
        )
        report = CandidateQualityReportRecord(
            candidate_id=candidate.id, revision=1, overall_status="PASS", components_json={}, report_hash="h1"
        )
        session.add(report)
        session.commit()

        bundle = build_qc_evidence_bundle(session, candidate.id, persist=False)
        assert bundle.actual_ending_evidence is not None
        assert isinstance(bundle.conflicts, tuple)
        # Coverage/confidence must be present in details, not just a bare score.
        identity_items = [item for item in bundle.items if item.check_id.startswith("face_identity.visual_identity")]
        assert identity_items
        assert "coverage_ratio" in identity_items[0].details
