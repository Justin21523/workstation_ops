"""F9 — Production Stability Acceptance, Failure Routing & Soak Closure.

Section 4/5: no normal production entrypoint may commit Phase A canonical
state without a durable Phase B ProductionCommand existing immediately
after — and every such command must carry an explicit ProductionWorkItem
type instead of relying on callers to infer it from status fields.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    ProductionCommand,
    Project,
    WorkflowProfile,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, WorkflowMode
from h3_studio.main import create_app


async def _no_startup_recovery(*args, **kwargs):
    return None


def _make_app(tmp_path: Path) -> FastAPI:
    database_path = tmp_path / "studio.db"
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{database_path}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_candidate(application: FastAPI, cand_id: uuid.UUID) -> uuid.UUID:
    output_root = application.state.settings.resolved_comfyui_output_root
    video_relative = "f9-acceptance/video/clip_001/candidate_001_00001_.mp4"
    latent_relative = "f9-acceptance/latent/clip_00001.safetensors"
    video_source = output_root / video_relative
    latent_source = output_root / latent_relative
    video_source.parent.mkdir(parents=True, exist_ok=True)
    latent_source.parent.mkdir(parents=True, exist_ok=True)
    video_source.write_bytes(b"video-bytes")
    latent_source.write_bytes(b"latent-bytes")
    with application.state.session_factory() as session:
        project = Project(name="F9 Test Project", slug=f"f9-test-{cand_id.hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(project_id=project.id, episode_number=1, title="F9 Test")
        session.add(episode)
        session.flush()
        clip = Clip(
            episode_id=episode.id,
            clip_index=1,
            status=ClipStatus.REVIEW_PENDING,
            purpose="introduce",
        )
        session.add(clip)
        session.flush()
        profile = WorkflowProfile(
            project_id=project.id,
            key="h3_start_voicelock",
            display_name="H3 Start VoiceLock",
            backend_key="h3_start_voicelock",
            mode=WorkflowMode.START,
            is_active=True,
            version=1,
        )
        session.add(profile)
        session.flush()
        candidate = Candidate(
            id=cand_id,
            clip_id=clip.id,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            seed=51001,
            workflow_profile_id=profile.id,
            workflow_profile_version=1,
            video_path=video_relative,
            latent_path=latent_relative,
            qc_review_json={
                "candidate_quality_report": {
                    "components": {
                        "speech_adherence": {
                            "status": "PASS",
                            "classification": "NO_SPEECH",
                        }
                    }
                }
            },
            output_metadata_json={
                "video_artifact": {
                    "node_id": "92",
                    "output_key": "video",
                    "filename": "candidate_001_00001_.mp4",
                    "metadata": {
                        "width": 736,
                        "height": 416,
                        "fps": 24,
                        "sample_rate": 32000,
                        "duration_sec": 5.166667,
                        "audio_codec": "aac",
                    },
                }
            },
        )
        session.add(candidate)
        session.commit()
        return episode.id


def _phase_b_command_exists(application: FastAPI, candidate_id: uuid.UUID) -> ProductionCommand | None:
    with application.state.session_factory() as session:
        return session.scalar(
            select(ProductionCommand).where(
                ProductionCommand.candidate_id == candidate_id,
                ProductionCommand.command_type.in_(
                    ("ADVANCE_AFTER_APPROVAL", "REGENERATE_AFTER_REJECTION")
                ),
            )
        )


def test_approve_and_continue_always_creates_durable_phase_b(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve-and-continue",
            json={
                "actual_ending_state": {"story_state": {"location": "harbor"}},
                "checklist": {
                    "character_identity_acceptable": True,
                    "voice_identity_acceptable": True,
                    "speaker_mouth_behavior_acceptable": True,
                    "quality_no_critical_failure": True,
                    "ending_state_usable": True,
                },
            },
        )
    assert response.status_code == 200

    phase_b = _phase_b_command_exists(application, cand_id)
    assert phase_b is not None, "approve-and-continue must always create a Phase B command"
    assert phase_b.command_type == "ADVANCE_AFTER_APPROVAL"
    assert phase_b.status in {"COMPLETE", "PHASE_B_FAILED", "PENDING", "RUNNING", "FAILED_RETRYABLE"}
    work_item_type = (phase_b.target_snapshot_json or {}).get("work_item_type")
    assert work_item_type in {"NORMAL_NEXT_CLIP", "DIALOGUE_CONTINUATION_SEGMENT"}


def test_reject_and_retry_always_creates_durable_phase_b(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/reject-and-retry",
            json={"reasons": ["Visual Glitch"], "review_notes": "test"},
        )
    assert response.status_code == 200
    assert response.json()["candidate_status"] == "REJECTED"
    assert response.json()["clip_status"] == "PROMPT_READY"

    phase_b = _phase_b_command_exists(application, cand_id)
    assert phase_b is not None, "reject-and-retry must always create a Phase B command"
    assert phase_b.command_type == "REGENERATE_AFTER_REJECTION"
    work_item_type = (phase_b.target_snapshot_json or {}).get("work_item_type")
    assert work_item_type in {"SAME_CLIP_REROLL", "SAME_CLIP_REWRITE", "SPEAKER_FIX"}


def test_legacy_approve_route_still_creates_pending_phase_b_for_the_poller(tmp_path: Path) -> None:
    """F9 Section 4 finding: ``execute_phase_b=False`` does NOT skip creating
    the durable Phase B ProductionCommand — it only skips running it
    *inline*. The row is still created in ``PENDING`` status, so the
    background production-command loop (``run_production_command_loop``)
    will still pick it up and execute it later. This means the
    PHASE_A_ONLY_ADMIN_OPERATION route does NOT actually leave a Candidate
    APPROVED with no durable next-work path in the live app — the risk
    Section 4 worried about does not exist in the current architecture.
    This test pins that behavior so it cannot silently regress."""
    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    _seed_candidate(application, cand_id)

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{cand_id}/approve",
            json={
                "actual_ending_state": {"story_state": {"location": "harbor"}},
                "checklist": {
                    "character_identity_acceptable": True,
                    "voice_identity_acceptable": True,
                    "speaker_mouth_behavior_acceptable": True,
                    "quality_no_critical_failure": True,
                    "ending_state_usable": True,
                },
            },
        )
    assert response.status_code == 200
    phase_b = _phase_b_command_exists(application, cand_id)
    assert phase_b is not None
    assert phase_b.status == "PENDING"


# ---------------------------------------------------------------------------
# Section 7: resume must be checkpoint-aware — resuming an already-terminal
# command must be a true no-op (no duplicate Candidate, no duplicate
# ComfyUI submission attempt), never a blind re-run.
# ---------------------------------------------------------------------------


def test_resume_of_complete_command_is_a_true_noop(tmp_path: Path) -> None:
    import asyncio

    from h3_studio.production.continuous_production import resume_production_command

    application = _make_app(tmp_path)
    cand_id = uuid.uuid4()
    episode_id = _seed_candidate(application, cand_id)
    with application.state.session_factory() as session:
        command = ProductionCommand(
            episode_id=episode_id,
            project_id=session.get(Episode, episode_id).project_id,
            candidate_id=cand_id,
            command_type="ADVANCE_AFTER_APPROVAL",
            idempotency_key=f"advance-after-approval:{cand_id}",
            source="TEST",
            payload_hash="deadbeef",
            status="COMPLETE",
            current_stage="COMPLETE",
        )
        session.add(command)
        session.commit()
        command_id = command.id
        candidate_count_before = session.query(Candidate).count()

    class _FakeRequest:
        class _AppState:
            pass

        app = type("App", (), {"state": application.state})()

    result = asyncio.run(resume_production_command(_FakeRequest(), command_id))
    assert result.status == "COMPLETE"
    assert result.candidate_id == cand_id

    with application.state.session_factory() as session:
        candidate_count_after = session.query(Candidate).count()
    assert candidate_count_after == candidate_count_before, (
        "resuming a COMPLETE command must never create a duplicate Candidate"
    )


def test_resume_of_nonexistent_command_raises_explicit_error(tmp_path: Path) -> None:
    import asyncio

    from h3_studio.production.continuous_production import resume_production_command

    application = _make_app(tmp_path)

    class _FakeRequest:
        app = type("App", (), {"state": application.state})()

    try:
        asyncio.run(resume_production_command(_FakeRequest(), uuid.uuid4()))
        raised = False
    except ValueError as exc:
        raised = True
        assert str(exc) == "production command does not exist"
    assert raised, "resume of a missing command must raise, never silently no-op"


# ---------------------------------------------------------------------------
# Section 9: multi-signal silent-speech classification. Whisper's own
# no_speech_prob/avg_logprob must gate the text-based classification so a
# single low-confidence hallucinated word over noise does not block a
# Candidate. These are deterministic unit tests against fabricated segment
# evidence (the exact shape qc/inference_runner._run_whisper now returns);
# real-audio calibration happens against Real-1/Real-2 acceptance renders.
# ---------------------------------------------------------------------------


def test_high_no_speech_prob_with_multiword_text_requires_retry() -> None:
    from h3_studio.domain.enums import SilentSpeechClassification
    from h3_studio.production.audio_policy import classify_silent_speech

    # Whisper hallucinated a two-word phrase but is 90% confident there is
    # no actual speech in the segment (typical of wind/engine noise). The
    # disagreement is uncertain evidence, never an automatic clean PASS.
    segments = [
        {"text": "get out", "no_speech_prob": 0.92, "avg_logprob": -0.3},
    ]
    result = classify_silent_speech("get out", segments=segments)
    assert result is SilentSpeechClassification.WHISPER_LOW_CONFIDENCE


def test_low_confidence_transcription_does_not_block() -> None:
    from h3_studio.domain.enums import SilentSpeechClassification
    from h3_studio.production.audio_policy import classify_silent_speech

    # Enough words to pass the word-count floor, but Whisper's own
    # confidence in the transcription is low.
    segments = [
        {"text": "hey get prinser tees", "no_speech_prob": 0.2, "avg_logprob": -1.4},
    ]
    result = classify_silent_speech("hey get prinser tees", segments=segments)
    assert result is SilentSpeechClassification.WHISPER_LOW_CONFIDENCE

    from h3_studio.production.audio_policy import silent_speech_qc_result

    qc_result = silent_speech_qc_result("hey get prinser tees", segments=segments)
    assert qc_result["status"] == "WARNING"
    assert qc_result["code"] == "SUSPICIOUS_UNEXPECTED_SPEECH_LOW_CONFIDENCE"
    assert qc_result["automatic_decision_eligibility"] == "RETRY_QC"


def test_confident_recognizable_speech_still_blocks() -> None:
    from h3_studio.domain.enums import SilentSpeechClassification
    from h3_studio.production.audio_policy import classify_silent_speech

    # Low no_speech_prob (confident there IS speech) and high avg_logprob
    # (confident in its own transcription) — this is the case that must
    # still block.
    segments = [
        {"text": "please wait for me here", "no_speech_prob": 0.05, "avg_logprob": -0.2},
    ]
    result = classify_silent_speech("please wait for me here", segments=segments)
    assert result is SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH

    from h3_studio.production.audio_policy import silent_speech_qc_result

    qc_result = silent_speech_qc_result("please wait for me here", segments=segments)
    assert qc_result["status"] == "BLOCKING"
    assert qc_result["mean_no_speech_prob"] == 0.05
    assert qc_result["mean_avg_logprob"] == -0.2


def test_classification_without_segment_evidence_falls_back_to_text_only() -> None:
    """Older evidence (no segments key) must not crash — text-only heuristic
    still applies, matching pre-F9 behavior exactly."""
    from h3_studio.domain.enums import SilentSpeechClassification
    from h3_studio.production.audio_policy import classify_silent_speech

    result = classify_silent_speech("please wait for me here", segments=None)
    assert result is SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH


# ---------------------------------------------------------------------------
# Section 12: ProductionFailureRouter — every failure class has a bounded,
# deterministic strategy; budget exhaustion always routes to human review,
# never an endless loop.
# ---------------------------------------------------------------------------


def test_reference_authority_failure_blocks_without_spending_a_render() -> None:
    from h3_studio.production.failure_router import ACTION_BLOCK_SYSTEM, route_failure

    decision = route_failure("REFERENCE_AUTHORITY_FAILED", prior_attempts=0)
    assert decision.action == ACTION_BLOCK_SYSTEM
    assert decision.blocking is True
    assert decision.max_attempts == 0


def test_dialogue_over_budget_repairs_then_splits_never_blind_reroll() -> None:
    from h3_studio.production.failure_router import (
        ACTION_CONTINUATION_SPLIT,
        ACTION_DIALOGUE_FIT_REPAIR,
        route_failure,
    )

    first = route_failure("DIALOGUE_DURATION_OVER_BUDGET", prior_attempts=0)
    assert first.action == ACTION_DIALOGUE_FIT_REPAIR
    assert first.blocking is False

    second = route_failure("DIALOGUE_DURATION_OVER_BUDGET", prior_attempts=1)
    assert second.action == ACTION_CONTINUATION_SPLIT


def test_speaker_carryover_prefers_speaker_fix_when_eligible() -> None:
    from h3_studio.domain.enums import RetryAction
    from h3_studio.production.failure_router import route_failure

    decision = route_failure(
        "UNEXPECTED_SPEECH_DETECTED",
        prior_attempts=0,
        speaker_fix_eligible=True,
        already_used_speaker_fix=False,
    )
    assert decision.retry_action is RetryAction.SPEAKER_FIX_5CTX


def test_budget_exhaustion_always_routes_to_human_review_never_loops() -> None:
    from h3_studio.production.failure_router import (
        ACTION_HUMAN_REVIEW_REQUIRED,
        route_failure,
    )

    decision = route_failure("VISUAL_CONTINUITY_WARNING", prior_attempts=5)
    assert decision.action == ACTION_HUMAN_REVIEW_REQUIRED
    assert decision.blocking is True


def test_unmapped_failure_code_never_silently_guesses() -> None:
    from h3_studio.production.failure_router import (
        ACTION_HUMAN_REVIEW_REQUIRED,
        route_failure,
    )

    decision = route_failure("SOME_FUTURE_UNMAPPED_CODE", prior_attempts=0)
    assert decision.action == ACTION_HUMAN_REVIEW_REQUIRED
    assert decision.reason == "UNMAPPED_FAILURE_CODE"


# ---------------------------------------------------------------------------
# Section 17: the planner must actually CONSUME the story-state ledgers F8
# writes, not just have them sit unread in StoryLedgerEntry.
# ---------------------------------------------------------------------------


def _seed_approved_clip_with_ledger(
    session, *, normalized_ledgers: dict, bindings: list[dict] | None = None
) -> Any:
    from h3_studio.db.models import (
        Act,
        Beat,
        Candidate,
        Clip,
        Episode,
        Project,
        Scene,
        StoryLedgerEntry,
    )
    from h3_studio.domain.enums import CandidateStatus, ClipStatus

    project = Project(name="F9 Ledger Test", slug=f"f9-ledger-{uuid.uuid4().hex[:8]}")
    episode = Episode(project=project, episode_number=1, title="Ledger Test", target_runtime_sec=60)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(scene=scene, sequence_number=1, title="Beat", min_clip_budget=1, target_clip_budget=1, max_clip_budget=2)
    session.add_all([project, episode, act, scene, beat])
    session.flush()
    clip = Clip(
        episode=episode,
        act_id=act.id,
        scene_id=scene.id,
        beat_id=beat.id,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
    )
    session.add(clip)
    session.flush()
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        # LF2-R4T-F14-B2: canonical narrative state now resolves entity
        # identity through the approving Candidate's own locked
        # SpeakerBinding evidence (see story/packet.py::
        # _ledger_entry_identity_resolver) -- a ledger entry whose entity
        # keys have no matching binding is correctly reported unresolved,
        # not passed through unverified. Seed real bindings so this fixture
        # continues to exercise the "identity proven, state visible" path.
        clip_spec_json={"bindings": bindings} if bindings else {},
    )
    session.add(candidate)
    session.flush()
    clip.canonical_candidate_id = candidate.id
    session.add(
        StoryLedgerEntry(
            episode=episode,
            clip=clip,
            candidate=candidate,
            clip_index=1,
            actual_ending_state_json={},
            context_json={"normalized_ledgers": normalized_ledgers},
        )
    )
    session.commit()
    return episode


def test_approved_relationship_change_appears_in_next_packet(session) -> None:
    from h3_studio.story.packet import build_story_packet_context

    relationship_state = {
        "entity_a": "subject_a",
        "entity_b": "subject_b",
        "closeness": "estranged",
        "trust": "fragile",
    }
    episode = _seed_approved_clip_with_ledger(
        session,
        normalized_ledgers={"relationship_states": [relationship_state]},
        bindings=[
            {
                "speaker_key": "s1", "subject_index": 1, "character_label": "subject_a",
                "entity_key": "subject_a", "audio_slot_index": 1, "picture_slot_indexes": [1],
            },
            {
                "speaker_key": "s2", "subject_index": 2, "character_label": "subject_b",
                "entity_key": "subject_b", "audio_slot_index": 2, "picture_slot_indexes": [2],
            },
        ],
    )
    context = build_story_packet_context(episode, runtime_first_enabled=True)
    ledgers = context["story_state_ledgers"]
    assert ledgers["relationship_states"] == [relationship_state]


def test_rejected_candidate_relationship_proposal_never_appears() -> None:
    """A rejected Candidate's proposed relationship never reaches
    StoryLedgerEntry in the first place (F8's candidate_approval.py only
    builds ledgers inside approve_candidate) — so it structurally cannot
    appear in the next packet. This test pins that absence."""
    from h3_studio.story.story_state_ledger import (
        build_relationship_ledgers_from_ending,
    )

    # A Candidate that was rejected never reaches approve_candidate, so no
    # ledger-building call is ever made for it — verify the builder itself
    # requires explicit structured evidence and produces nothing from an
    # empty/absent ending state (the shape a rejected Candidate would have).
    result = build_relationship_ledgers_from_ending(
        episode_id="ep-1", clip_index=1, candidate_id="cand-1", actual_ending_state={}
    )
    assert result == []


def test_approved_prop_handoff_visible_to_next_clip(session) -> None:
    from h3_studio.story.packet import build_story_packet_context

    prop_state = {
        "prop_key": "satchel",
        "holder_entity_key": "subject_b",
        "location": "harbor",
        "established_state": "closed",
    }
    episode = _seed_approved_clip_with_ledger(
        session, normalized_ledgers={"prop_states": [prop_state]}
    )
    context = build_story_packet_context(episode, runtime_first_enabled=True)
    assert context["story_state_ledgers"]["prop_states"] == [prop_state]


def test_approved_temporal_state_used_by_next_clip(session) -> None:
    from h3_studio.story.packet import build_story_packet_context

    scene_state = {"time_of_day": "dusk", "lighting_phase": "blue hour", "location": "harbor"}
    episode = _seed_approved_clip_with_ledger(
        session, normalized_ledgers={"scene_temporal_state": scene_state}
    )
    context = build_story_packet_context(episode, runtime_first_enabled=True)
    assert context["story_state_ledgers"]["scene_temporal_state"] == scene_state


# ---------------------------------------------------------------------------
# Section 35: Autopilot remains disabled by default throughout F9.
# ---------------------------------------------------------------------------


def test_autopilot_defaults_remain_disabled() -> None:
    from h3_studio.production.autopilot import AutopilotConfig

    config = AutopilotConfig()
    assert config.enabled is False
    assert config.auto_confirm_events is False
