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
    validate_cross_clip_continuity,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.review_command_service import execute_review_command
from h3_studio.production.speaker_binding import (
    SpeakerBinding,
    SpeakerPromptPlan,
    build_speaker_locked_prompt_blocks,
)
from h3_studio.story.progress import (
    record_approved_clip_progress,
    resolve_story_position_for_next_clip,
)


def _setup_multi_project_hierarchy(session: Session) -> tuple[Project, Episode, Project, Episode]:
    # Project A
    proj_a = Project(name="Project A", slug=f"proj-a-{uuid.uuid4().hex[:8]}")
    ep_a = Episode(project=proj_a, episode_number=1, title="Episode A1")
    act_a = Act(episode=ep_a, sequence_number=1, title="Act A1")
    scene_a = Scene(act=act_a, sequence_number=1, title="Scene A1")
    beat_a1 = Beat(
        scene=scene_a,
        sequence_number=1,
        title="Beat A1",
        required_events_json=["Event A1"],
        min_clip_budget=1,
        target_clip_budget=1,
        max_clip_budget=2,
    )
    beat_a2 = Beat(
        scene=scene_a,
        sequence_number=2,
        title="Beat A2",
        required_events_json=["Event A2"],
        min_clip_budget=1,
        target_clip_budget=1,
        max_clip_budget=2,
    )

    # Project B
    proj_b = Project(name="Project B", slug=f"proj-b-{uuid.uuid4().hex[:8]}")
    ep_b = Episode(project=proj_b, episode_number=1, title="Episode B1")
    act_b = Act(episode=ep_b, sequence_number=1, title="Act B1")
    scene_b = Scene(act=act_b, sequence_number=1, title="Scene B1")
    beat_b1 = Beat(
        scene=scene_b,
        sequence_number=1,
        title="Beat B1",
        required_events_json=["Event B1"],
        min_clip_budget=1,
        target_clip_budget=1,
        max_clip_budget=2,
    )

    session.add_all([proj_a, ep_a, act_a, scene_a, beat_a1, beat_a2, proj_b, ep_b, act_b, scene_b, beat_b1])
    session.commit()
    return proj_a, ep_a, proj_b, ep_b


# Scenario 1: Multi-clip progression -> Beat 1 complete -> Clip 3 targets Beat 2
def test_clip1_e1_clip2_e2_e3_advances_to_beat2(session: Session):
    _, ep_a, _, _ = _setup_multi_project_hierarchy(session)
    act = ep_a.acts[0]
    scene = act.scenes[0]
    beat_1, beat_2 = scene.beats[0], scene.beats[1]
    beat_1.required_events_json = ["E1", "E2", "E3"]
    session.commit()

    # Clip 1 approved confirming E1
    clip_1 = Clip(episode=ep_a, act=act, scene=scene, beat=beat_1, clip_index=1, status=ClipStatus.ACCEPTED)
    cand_1 = Candidate(clip=clip_1, candidate_number=1, status=CandidateStatus.APPROVED)
    clip_1.canonical_candidate = cand_1
    session.add_all([clip_1, cand_1])
    session.commit()
    record_approved_clip_progress(ep_a, clip_1, confirmed_events=["E1"], exit_condition_met=False)
    session.commit()

    # Clip 2 approved confirming E2 and E3 with exit condition met
    clip_2 = Clip(episode=ep_a, act=act, scene=scene, beat=beat_1, clip_index=2, status=ClipStatus.ACCEPTED)
    cand_2 = Candidate(clip=clip_2, candidate_number=1, status=CandidateStatus.APPROVED)
    clip_2.canonical_candidate = cand_2
    session.add_all([clip_2, cand_2])
    session.commit()
    record_approved_clip_progress(ep_a, clip_2, confirmed_events=["E2", "E3"], exit_condition_met=True)
    session.commit()

    # Assert Beat 1 complete and story head advances to Beat 2
    session.refresh(beat_1)
    assert beat_1.progress_json.get("status") == "COMPLETED"
    pos = resolve_story_position_for_next_clip(ep_a, runtime_first_enabled=True)
    assert pos.beat_id == str(beat_2.id)
    assert pos.clip_index == 3


# Scenario 2: Candidate number collision hardening (Clip 1 Cand 1 vs Clip 2 Cand 1 vs Clip 3 Cand 1)
def test_zero_candidate_number_collision(session: Session):
    _, ep_a, _, _ = _setup_multi_project_hierarchy(session)
    act = ep_a.acts[0]
    scene = act.scenes[0]
    beat = scene.beats[0]

    # Create Clip 1 Cand 1, Clip 2 Cand 1, Clip 3 Cand 1
    clip_1 = Clip(episode=ep_a, act=act, scene=scene, beat=beat, clip_index=1, status=ClipStatus.ACCEPTED)
    cand_1 = Candidate(
        clip=clip_1, candidate_number=1, status=CandidateStatus.APPROVED,
        canonical_video_path="/path/to/clip1_cand1.mp4", canonical_latent_path="/path/to/clip1_cand1.safetensors"
    )
    clip_1.canonical_candidate = cand_1
    session.add_all([clip_1, cand_1])
    session.flush()

    clip_2 = Clip(episode=ep_a, act=act, scene=scene, beat=beat, clip_index=2, status=ClipStatus.ACCEPTED, previous_canonical_clip_id=clip_1.id)
    cand_2 = Candidate(
        clip=clip_2, candidate_number=1, status=CandidateStatus.APPROVED,
        canonical_video_path="/path/to/clip2_cand1.mp4", canonical_latent_path="/path/to/clip2_cand1.safetensors"
    )
    clip_2.canonical_candidate = cand_2
    session.add_all([clip_2, cand_2])
    session.flush()

    clip_3 = Clip(episode=ep_a, act=act, scene=scene, beat=beat, clip_index=3, status=ClipStatus.REVIEW_PENDING, previous_canonical_clip_id=clip_2.id)
    cand_3 = Candidate(
        clip=clip_3, candidate_number=1, status=CandidateStatus.REVIEW_PENDING,
        video_path="/path/to/clip3_cand1.mp4", latent_path="/path/to/clip3_cand1.safetensors"
    )
    session.add_all([clip_3, cand_3])
    session.commit()

    # Query Clip 3's previous canonical candidate
    prev_clip = session.get(Clip, clip_3.previous_canonical_clip_id)
    assert prev_clip is not None
    assert prev_clip.canonical_candidate_id == cand_2.id
    assert prev_clip.canonical_candidate_id != cand_1.id
    assert prev_clip.canonical_candidate.canonical_latent_path == "/path/to/clip2_cand1.safetensors"


# Scenario 3: Multi-project / multi-episode scope isolation
def test_multi_project_multi_episode_scope_isolation(session: Session):
    proj_a, ep_a, proj_b, ep_b = _setup_multi_project_hierarchy(session)

    clip_a = Clip(episode=ep_a, clip_index=2, status=ClipStatus.REVIEW_PENDING)
    cand_a = Candidate(clip=clip_a, candidate_number=1, status=CandidateStatus.REVIEW_PENDING)

    clip_b = Clip(episode=ep_b, clip_index=2, status=ClipStatus.REVIEW_PENDING)
    cand_b = Candidate(clip=clip_b, candidate_number=1, status=CandidateStatus.REVIEW_PENDING)

    session.add_all([clip_a, cand_a, clip_b, cand_b])
    session.commit()

    # Scoped retrieval must not cross-leak
    loaded_cand_a = session.get(Candidate, cand_a.id)
    assert loaded_cand_a.clip.episode.project_id == proj_a.id
    assert loaded_cand_a.clip.episode.project_id != proj_b.id


# Scenario 4: Cross-clip continuity quality gate blocks unmotivated reset
def test_cross_clip_continuity_blocks_motion_reset():
    spec = ClipSpec(
        purpose="Luca at lookout",
        story_intent="Luca looks at harbor",
        actions="Luca stands still at the lookout looking at harbor",  # Static reset!
        ending_state="Luca stands still",
        camera="Wide shot",
        style="Pixar 3D",
        continuity="Luca stands still",
        audio="Ambience",
        bindings=(
            SpeakerBinding(speaker_key="luca", subject_index=1, character_label="Luca", audio_slot_index=1),
        ),
        beat_events_advanced=(),
    )
    packet = StoryPacket(
        episode_title="E1", act_title="Act 1", scene_title="Scene 1", beat_title="Beat 1",
        goal="Look out", conflict="None", required_change="None",
        clip_index=3,
        valid_speakers=("luca",),
        current_beat={"id": "beat-1", "title": "Lookout", "required_events": ["Event 1"]},
        beat_progress={"accepted_clip_count": 2, "required_events_remaining": ["Event 1"]},
        recent_accepted_clips=[
            {
                "purpose": "Luca moves toward town",
                "actions": "Luca steps forward and begins to walk out of the frame toward the path.",
                "actual_ending_state": {"position": "Luca has stepped forward and is moving out of the frame."},
            }
        ],
    )

    errors = validate_cross_clip_continuity(spec, packet)
    assert len(errors) == 1
    assert "CROSS_CLIP_CONTINUITY" in errors[0]


# Scenario 5: Cross-clip continuity quality gate passes when aligned
def test_cross_clip_continuity_passes_when_aligned():
    spec = ClipSpec(
        purpose="Luca continues along path",
        story_intent="Luca moves forward",
        actions="Luca continues walking along the downhill path, looking ahead",
        ending_state="Luca arrives at path bend",
        camera="Tracking medium shot",
        style="Pixar 3D",
        continuity="Continuing from Luca walking along path",
        audio="Ambience",
        bindings=(
            SpeakerBinding(speaker_key="luca", subject_index=1, character_label="Luca", audio_slot_index=1),
        ),
        beat_events_advanced=(),
    )
    packet = StoryPacket(
        episode_title="E1", act_title="Act 1", scene_title="Scene 1", beat_title="Beat 1",
        goal="Walk", conflict="None", required_change="None",
        clip_index=3,
        valid_speakers=("luca",),
        current_beat={"id": "beat-1", "title": "Lookout", "required_events": ["Event 1"]},
        beat_progress={"accepted_clip_count": 2, "required_events_remaining": ["Event 1"]},
        recent_accepted_clips=[
            {
                "purpose": "Luca moves toward town",
                "actions": "Luca steps forward and begins to walk out of the frame toward the path.",
                "actual_ending_state": {"position": "Luca is moving out of the frame."},
            }
        ],
    )

    errors = validate_cross_clip_continuity(spec, packet)
    assert len(errors) == 0


# Scenario 6: Runtime voice slot authority and prompt locks
def test_runtime_voice_slot_authority_in_prompt_blocks():
    luca_binding = SpeakerBinding(speaker_key="luca", subject_index=1, character_label="Luca", audio_slot_index=1)
    alberto_binding = SpeakerBinding(speaker_key="alberto", subject_index=2, character_label="Alberto", audio_slot_index=2)

    plan = SpeakerPromptPlan(
        bindings=(luca_binding, alberto_binding),
        dialogue_turns=(),
        style="Pixar 3D",
        continuity="Continuing",
        story_intent="Reunion",
        camera="Wide",
        actions="Luca walks down",
        audio="Ambience",
        ending_state="Reunion ready",
    )

    blocks = build_speaker_locked_prompt_blocks(plan)
    cont_block = next(b for b in blocks if b["key"] == "continuity")
    assert "SEAMLESS CONTINUATION CONTRACT:" in cont_block["content"]
    assert "BEGIN FROM THE EXACT APPROVED ENDING STATE" in cont_block["content"]


# Scenario 7: ReviewCommandService rejection rebuilds fresh StoryPacket
@pytest.mark.asyncio
async def test_rejection_with_story_inconsistency_rebuilds_from_current_head(session: Session, tmp_path: Path):
    _, ep_a, _, _ = _setup_multi_project_hierarchy(session)
    act = ep_a.acts[0]
    scene = act.scenes[0]
    beat_1, _ = scene.beats[0], scene.beats[1]
    beat_1.required_events_json = ["E1"]
    beat_1.progress_json = {"status": "COMPLETED", "completed_events": ["E1"], "exit_condition_met": True}

    clip_3 = Clip(episode=ep_a, act=act, scene=scene, beat=beat_1, clip_index=3, status=ClipStatus.REVIEW_PENDING)
    cand_3 = Candidate(
        clip=clip_3, candidate_number=1, status=CandidateStatus.REVIEW_PENDING,
        clip_spec_json={"beat_events_advanced": []}
    )
    session.add_all([clip_3, cand_3])
    session.commit()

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
            cand_3.id,
            action="reject",
            reason=ReviewReason.STORY_BEAT_INCONSISTENCY.value,
            source="DISCORD",
        )

        assert result["status"] == "rejected"
        mock_auto.assert_called_once()
        assert mock_auto.call_args[1]["trigger"] == "AUTO_REJECT"

    reloaded_cand = session.get(Candidate, cand_3.id)
    assert reloaded_cand.status == CandidateStatus.REJECTED


# Scenario 8: Continuity evidence consistency across desktop review payload
def test_continuity_evidence_consistency_across_views(session: Session, tmp_path: Path):
    _, ep_a, _, _ = _setup_multi_project_hierarchy(session)
    act = ep_a.acts[0]
    scene = act.scenes[0]
    beat = scene.beats[0]

    clip = Clip(episode=ep_a, act=act, scene=scene, beat=beat, clip_index=2, status=ClipStatus.REVIEW_PENDING)
    cand = Candidate(
        clip=clip, candidate_number=1, status=CandidateStatus.REVIEW_PENDING,
        video_context=22, audio_context=22,
        video_path="video.mp4", latent_path="latent.safetensors",
        output_metadata_json={
            "video_artifact": {"metadata": {"duration_sec": 5.0}},
            "continuity_frames": {"first_frame": "/path/first.jpg", "last_frame": "/path/last.jpg"},
        }
    )
    session.add_all([clip, cand])
    session.commit()

    from h3_studio.api.routes.review import _candidate_detail, _review_card
    detail = _candidate_detail(cand)
    assert detail.video_context == 22
    assert detail.audio_context == 22

    card = _review_card(cand)
    assert card.latent.get("video_context") == 22
    assert card.latent.get("audio_context") == 22
    assert card.media.get("output_metadata", {}).get("continuity_frames", {}).get("first_frame") == "/path/first.jpg"

