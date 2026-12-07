from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Episode,
    Project,
    Scene,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReviewReason,
)
from h3_studio.planning.quality_gate import (
    detect_micro_action_repetition,
    validate_beat_events_proposal,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.review_command_service import execute_review_command
from h3_studio.production.review_evidence import ReviewEvidence
from h3_studio.production.speaker_binding import (
    SpeakerBinding,
    SpeakerPromptPlan,
    build_speaker_locked_prompt_blocks,
)
from h3_studio.story.progress import (
    record_approved_clip_progress,
    resolve_story_position_for_next_clip,
)


def _setup_test_story_hierarchy(session: Session) -> tuple[Project, Episode, Act, Scene, Beat, Beat]:
    project = Project(name="Test Project", slug=f"test-proj-{uuid.uuid4().hex[:8]}")
    episode = Episode(project=project, episode_number=1, title="Episode 1")
    act = Act(episode=episode, sequence_number=1, title="Act 1")
    scene = Scene(act=act, sequence_number=1, title="Scene 1")
    beat_1 = Beat(
        scene=scene,
        sequence_number=1,
        title="Beat 1: Luca Looks at Harbor",
        required_events_json=["Luca stops at lookout", "Luca looks down at harbor"],
        min_clip_budget=1,
        target_clip_budget=2,
        max_clip_budget=3,
    )
    beat_2 = Beat(
        scene=scene,
        sequence_number=2,
        title="Beat 2: Alberto Appears",
        required_events_json=["Alberto calls out to Luca", "Luca turns to Alberto"],
        min_clip_budget=1,
        target_clip_budget=2,
        max_clip_budget=3,
    )
    session.add_all([project, episode, act, scene, beat_1, beat_2])
    session.commit()
    return project, episode, act, scene, beat_1, beat_2


def test_story_progress_advancement_through_multiple_clips(session: Session, tmp_path: Path):
    _project, episode, act, scene, beat_1, beat_2 = _setup_test_story_hierarchy(session)

    # Initially at Beat 1
    pos1 = resolve_story_position_for_next_clip(episode, runtime_first_enabled=True)
    assert pos1.beat_id == str(beat_1.id)
    assert pos1.clip_index == 1
    assert pos1.required_events_satisfied == ()
    assert pos1.required_events_remaining == ("luca looks down at harbor", "luca stops at lookout")

    # Simulate Clip 1 approved with Event 1 confirmed
    clip_1 = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat_1,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"location": "lookout"},
    )
    cand_1 = Candidate(
        clip=clip_1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        clip_spec_json={"beat_events_advanced": ["Luca stops at lookout"]},
    )
    clip_1.canonical_candidate = cand_1
    session.add_all([clip_1, cand_1])
    session.commit()

    record_approved_clip_progress(
        episode,
        clip_1,
        confirmed_events=["Luca stops at lookout"],
        exit_condition_met=False,
    )
    session.commit()

    # Still on Beat 1 (1 event satisfied, 1 remaining)
    pos2 = resolve_story_position_for_next_clip(episode, runtime_first_enabled=True)
    assert pos2.beat_id == str(beat_1.id)
    assert pos2.clip_index == 2
    assert pos2.required_events_satisfied == ("luca stops at lookout",)
    assert pos2.required_events_remaining == ("luca looks down at harbor",)

    # Simulate Clip 2 approved with Event 2 confirmed -> Beat 1 satisfied -> advance to Beat 2
    clip_2 = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat_1,
        clip_index=2,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"location": "lookout edge"},
    )
    cand_2 = Candidate(
        clip=clip_2,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        clip_spec_json={"beat_events_advanced": ["Luca looks down at harbor"]},
    )
    clip_2.canonical_candidate = cand_2
    session.add_all([clip_2, cand_2])
    session.commit()

    record_approved_clip_progress(
        episode,
        clip_2,
        confirmed_events=["Luca looks down at harbor"],
        exit_condition_met=True,
    )
    session.commit()

    # Now resolved to Beat 2!
    pos3 = resolve_story_position_for_next_clip(episode, runtime_first_enabled=True)
    assert pos3.beat_id == str(beat_2.id)
    assert pos3.clip_index == 3
    assert pos3.required_events_satisfied == ()
    assert pos3.required_events_remaining == ("alberto calls out to luca", "luca turns to alberto")


def test_silent_clip_7_line_prompt_contract():
    binding = SpeakerBinding(
        speaker_key="luca",
        subject_index=1,
        character_label="Luca Paguro",
        picture_slot_indexes=(1, 2),
        audio_slot_index=1,
    )
    plan = SpeakerPromptPlan(
        bindings=(binding,),
        dialogue_turns=(),  # Silent Clip
        style="Pixar 3D animation",
        continuity="Continuing from lookout",
        story_intent="Luca looks down at the sea",
        camera="Wide establishing shot",
        actions="Luca stands silently looking down",
        audio="Gentle sea breeze",
        ending_state="Luca remains in place",
    )

    blocks = build_speaker_locked_prompt_blocks(plan)
    timeline_block = next(b for b in blocks if b["key"] == "action_dialogue_timeline")

    content = timeline_block["content"]
    assert "SILENT ACTION STATE:" in content
    assert "No active speaker is selected" in content
    assert "relaxed closed mouths" in content
    assert "environmental ambience only" in content


def test_quality_gate_detects_unadvanced_action_repetition():
    spec = ClipSpec(
        purpose="Luca stands at the lookout looking at harbor",
        story_intent="Luca looks at harbor",
        actions="Luca stops walking, looks down at harbor, takes a breath",
        ending_state="Luca stands at lookout",
        camera="Wide shot",
        style="Pixar 3D animation",
        continuity="Previous frame",
        audio="Breeze",
        bindings=(
            SpeakerBinding(
                speaker_key="luca",
                subject_index=1,
                character_label="Luca",
                audio_slot_index=1,
            ),
        ),
        beat_events_advanced=(),  # No event advanced!
    )

    packet = StoryPacket(
        episode_title="E1",
        act_title="Act 1",
        scene_title="Scene 1",
        beat_title="Beat 1",
        goal="Look down",
        conflict="Nervous",
        required_change="Decision",
        clip_index=3,
        valid_speakers=("luca",),
        current_beat={
            "id": "beat-1",
            "title": "Lookout",
            "required_events": ["Luca stops at lookout", "Luca turns to leave"],
        },
        beat_progress={
            "accepted_clip_count": 2,
            "required_events_remaining": ["Luca turns to leave"],
        },
        recent_accepted_clips=[
            {
                "purpose": "Luca stands at the lookout looking at harbor",
                "actions": "Luca stops walking, looks down at harbor, takes a breath",
            }
        ],
    )

    repetition_errors = detect_micro_action_repetition(spec, packet)
    assert len(repetition_errors) == 1
    assert "MICRO_ACTION_REPETITION" in repetition_errors[0]


def test_quality_gate_validates_llm_proposed_events():
    spec = ClipSpec(
        purpose="Luca meets Alberto",
        story_intent="Luca meets Alberto on the hill",
        actions="Luca walks down",
        ending_state="Luca arrives",
        camera="Wide shot",
        style="Pixar 3D",
        continuity="Lookout",
        audio="Ambience",
        bindings=(
            SpeakerBinding(
                speaker_key="luca",
                subject_index=1,
                character_label="Luca",
                audio_slot_index=1,
            ),
        ),
        beat_events_advanced=("Invented alien attack event",),  # Invalid!
    )

    packet = StoryPacket(
        episode_title="E1",
        act_title="Act 1",
        scene_title="Scene 1",
        beat_title="Beat 1",
        goal="Meet Alberto",
        conflict="Unknown friend",
        required_change="Friendship",
        clip_index=2,
        valid_speakers=("luca",),
        current_beat={
            "id": "beat-1",
            "title": "Lookout",
            "required_events": ["Luca stops at lookout", "Luca looks at harbor"],
        },
        beat_progress={
            "accepted_clip_count": 1,
            "required_events_remaining": ["Luca looks at harbor"],
        },
    )

    proposal_errors = validate_beat_events_proposal(spec, packet)
    assert len(proposal_errors) == 1
    assert "Proposed event 'Invented alien attack event' does not match" in proposal_errors[0]


@pytest.mark.asyncio
async def test_review_command_service_1_click_approve(session: Session, tmp_path: Path):
    _project, episode, act, scene, beat_1, _beat_2 = _setup_test_story_hierarchy(session)

    clip = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat_1,
        clip_index=1,
        status=ClipStatus.REVIEW_PENDING,
        purpose="Luca stops at lookout",
        expected_ending_state_json={"location": "lookout"},
    )
    cand = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="video.mp4",
        latent_path="latent.safetensors",
        clip_spec_json={
            "purpose": "Luca stops at lookout",
            "actions": "Luca stops walking and stands",
            "ending_state": "Luca stands at lookout looking forward",
            "beat_events_advanced": ["Luca stops at lookout"],
        },
        # Silent canonical promotion is fail-closed: the fixture must carry
        # an explicit terminal speech-QC result rather than relying on the
        # absence of evidence.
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
    )
    session.add_all([clip, cand])
    session.commit()

    # Create dummy files in comfyui_output_dir
    comfy_out = tmp_path / "comfy_out"
    comfy_out.mkdir(parents=True, exist_ok=True)
    (comfy_out / "video.mp4").write_bytes(b"dummy-video-content")
    (comfy_out / "latent.safetensors").write_bytes(b"dummy-latent-content")

    # Mock request and app state
    mock_request = MagicMock()
    mock_request.app.state.session_factory = lambda: session
    mock_settings = MagicMock()
    mock_settings.storage_mode = "LOCAL"
    mock_settings.resolved_comfyui_output_root = comfy_out
    mock_settings.resolved_canonical_video_root = tmp_path / "canonical_videos"
    mock_settings.resolved_canonical_latent_root = tmp_path / "canonical_latents"
    mock_request.app.state.settings = mock_settings

    # Mock auto_produce_next
    with patch("h3_studio.production.continuous_production.auto_produce_next") as mock_auto:
        mock_run = MagicMock()
        mock_run.run_id = uuid.uuid4()
        mock_run.candidate_id = uuid.uuid4()
        mock_run.status = "SUCCESS"
        mock_auto.return_value = mock_run

        result = await execute_review_command(
            mock_request,
            cand.id,
            action="approve",
            actual_ending_state=None,  # 1-Click Approve: No manual JSON!
            checklist={"character_identity_acceptable": True, "ending_matches_planned": True},
            review_evidence=ReviewEvidence(
                candidate_id=str(cand.id),
                ending_confirmation="MATCHES_PLANNED",
                confirmed_event_ids=("event-1",),
                exit_condition_met=True,
            ),
            source="TEST",
        )

        assert result["status"] == "approved"
        assert result["auto_status"] == "SUCCESS"
        mock_auto.assert_called_once()
        assert mock_auto.call_args[1]["trigger"] == "AUTO_APPROVE"

    # Verify Phase A committed state
    reloaded_cand = session.get(Candidate, cand.id)
    reloaded_clip = session.get(Clip, clip.id)
    reloaded_beat = session.get(Beat, beat_1.id)

    assert reloaded_cand.status is CandidateStatus.APPROVED
    assert reloaded_clip.status is ClipStatus.ACCEPTED
    assert reloaded_clip.canonical_candidate_id == cand.id

    # Verify Beat progress came only from explicit human-confirmed evidence.
    progress = reloaded_beat.progress_json
    assert progress is not None
    assert "luca stops at lookout" in progress.get("completed_events", [])
    assert progress.get("exit_condition_met") is True


@pytest.mark.asyncio
async def test_review_command_service_reject_preserves_story_progress(session: Session, tmp_path: Path):
    _project, episode, act, scene, beat_1, _beat_2 = _setup_test_story_hierarchy(session)

    clip = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat_1,
        clip_index=1,
        status=ClipStatus.REVIEW_PENDING,
        purpose="Luca stops at lookout",
    )
    cand = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="video.mp4",
        latent_path="latent.safetensors",
        clip_spec_json={
            "beat_events_advanced": ["Luca stops at lookout"],
        },
    )
    session.add_all([clip, cand])
    session.commit()

    initial_beat_progress = beat_1.progress_json

    mock_request = MagicMock()
    mock_request.app.state.session_factory = lambda: session
    mock_request.app.state.settings = MagicMock()

    with patch("h3_studio.production.continuous_production.auto_produce_next") as mock_auto:
        mock_run = MagicMock()
        mock_run.run_id = uuid.uuid4()
        mock_run.candidate_id = uuid.uuid4()
        mock_run.status = "SUCCESS"
        mock_auto.return_value = mock_run

        result = await execute_review_command(
            mock_request,
            cand.id,
            action="reject",
            reason=ReviewReason.CONTINUITY_BREAK.value,
            source="TEST",
        )

        assert result["status"] == "rejected"
        mock_auto.assert_called_once()
        assert mock_auto.call_args[1]["trigger"] == "AUTO_REJECT"

    reloaded_cand = session.get(Candidate, cand.id)
    reloaded_clip = session.get(Clip, clip.id)
    reloaded_beat = session.get(Beat, beat_1.id)

    assert reloaded_cand.status is CandidateStatus.REJECTED
    assert reloaded_cand.rejection_reason == ReviewReason.CONTINUITY_BREAK.value
    # Clip stays REVIEW_PENDING or advances to GENERATING on Phase B, never ACCEPTED
    assert reloaded_clip.status != ClipStatus.ACCEPTED
    # Beat progress MUST be preserved without advance
    assert reloaded_beat.progress_json == initial_beat_progress
