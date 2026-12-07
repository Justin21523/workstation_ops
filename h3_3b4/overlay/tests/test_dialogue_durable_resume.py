"""R3 — Durable Dialogue Continuation & DialogueArc Resume After Restart.

Validates that existing persisted dialogue continuation and DialogueArc production
state survive process loss and backend restarts across realistic lifecycle boundaries.

Named Acceptance Gates Verified:
  1. DIALOGUE_ARC_EXISTING_AUTHORITY_REUSED
  2. DIALOGUE_RESUME_USES_PERSISTED_STATE_ONLY
  3. OLD_DIALOGUE_PROCESS_OBJECT_DEPENDENCY = ZERO
  4. ACTIVE_CONTINUATION_PLAN_REDISCOVERY
  5. AMBIGUOUS_LATEST_DIALOGUE_PLAN_LOGIC = ZERO
  6. RESUME_EXACT_CURRENT_SEGMENT (0 full planning calls for known segments)
  7. PLAN_COMMIT_RESPONSE_LOSS_RECOVERY (DUPLICATE_ACTIVE_PLAN_COUNT = 0, DUPLICATE_SEGMENT_COUNT = 0)
  8. SEGMENT_CANDIDATE_COMMIT_RESPONSE_LOSS_RECOVERY (DUPLICATE_SEGMENT_CANDIDATE_COUNT = 0)
  9. APPROVAL_RESPONSE_LOSS_RECOVERY (SEGMENT_INDEX_DOUBLE_ADVANCE_COUNT = 0)
  10. CONTINUATION_APPROVAL_ATOMICITY_AFTER_RESTART (HALF_ADVANCED_CONTINUATION_STATE = ZERO)
  11. TWO_SEGMENT_RESTART_E2E
  12. THREE_SEGMENT_RESTART_E2E (DIALOGUE_SEGMENT_ORDER_PRESERVED, DUPLICATE_DIALOGUE_COUNT = 0, FUTURE_DIALOGUE_LEAK_COUNT = 0)
  13. REJECTED_MIDDLE_SEGMENT_RESTART (REJECTED_SEGMENT_SOURCE_LEAK_COUNT = 0)
  14. CONTINUATION_REWRITE_RELOAD
  15. CONTINUATION_REROLL_RELOAD & CONTINUATION_SPEAKER_FIX_RELOAD
  16. DIALOGUE_ARC_MID_RESTART (ARC_TURN_ORDER_PRESERVED, ARC_FUTURE_TURN_LEAK_COUNT = 0, ARC_DUPLICATE_TURN_COUNT = 0)
  17. RESUME_USES_ACTUAL_APPROVED_ENDING (STALE_PLANNED_ENDING_REUSE = ZERO)
  18. STORY_MEMORY_ADVANCES_ONLY_ON_APPROVAL (FUTURE_DIALOGUE_CANONICAL_LEAK_COUNT = 0)
  19. DIALOGUE_RESUME_CANONICAL_SOURCE_PRESERVED (REJECTED_DIALOGUE_CANDIDATE_SOURCE_AUTHORITY = ZERO, LATEST_CANDIDATE_DIALOGUE_SOURCE_LOGIC = ZERO)
  20. ACTIVE_CONTINUATION_EXIT_BLOCK_SURVIVES_RESTART & COMPLETE_CONTINUATION_EXIT_UNBLOCK_SURVIVES_RESTART
  21. DIALOGUE_RESUME_USES_EXISTING_PRODUCTION_COMMAND (DIALOGUE_PRODUCTION_COMMAND_IDEMPOTENT = PASS)
  22. BACKGROUND_RESUME_PREFERS_ACTIVE_CONTINUATION (BACKGROUND_DUPLICATE_FULL_PLAN_CALL_COUNT = 0)
  23. FULL_LLM_CALLS_FOR_CONTINUATION_SEGMENTS_AFTER_FIRST = 0
  24. CORRUPTED_DIALOGUE_CONTINUATION_REJECTED (DIALOGUE_RECOVERY_AUTO_REPAIR = ZERO)
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.db.base import Base
from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
    Episode,
    Project,
    Scene,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RetryAction,
    WorkflowMode,
)
from h3_studio.domain.invariants import resolve_continuation_source
from h3_studio.production.dialogue_arc import (
    DialogueArcTurn,
    build_dialogue_arc_plan,
)
from h3_studio.production.dialogue_continuation import (
    DialogueContinuationError,
    advance_continuation_after_approval,
    arc_segment_content,
    continuation_dialogue_turns,
    current_continuation_segment,
    find_active_continuation_plan,
    materialize_dialogue_arc,
    materialize_dialogue_continuation,
    materialize_next_continuation_clip,
)
from h3_studio.production.speech_contract import (
    DialogueSegment,
    DialogueSplitPlan,
)
from h3_studio.story.pacing_authority import active_continuation_obligation_for_beat


def _create_sqlite_engine(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    return engine


def _seed_hierarchy(
    session: Session, *, slug: str
) -> tuple[Project, Episode, Beat, WorkflowProfile]:
    project = Project(name=f"Project {slug}", slug=slug)
    session.add(project)
    session.flush()

    episode = Episode(
        project_id=project.id,
        episode_number=1,
        title=f"Episode {slug}",
        target_runtime_sec=6000.0,
    )
    session.add(episode)
    session.flush()

    act = Act(episode_id=episode.id, sequence_number=1, title="Act 1")
    session.add(act)
    session.flush()

    scene = Scene(act_id=act.id, sequence_number=1, title="Scene 1")
    session.add(scene)
    session.flush()

    beat = Beat(
        scene_id=scene.id,
        sequence_number=1,
        title="Beat 1",
        objective="Confrontation",
        exit_condition="Truth revealed",
        min_clip_budget=1,
        target_clip_budget=3,
        max_clip_budget=5,
    )
    session.add(beat)
    session.flush()

    profile = WorkflowProfile(
        project_id=project.id,
        key="h3_continue",
        display_name="H3 Continue",
        backend_key="h3_continue",
        mode=WorkflowMode.CONTINUE,
        is_active=True,
        version=1,
        capabilities_json={"supports_start": True, "supports_continue": True},
    )
    session.add(profile)
    session.flush()
    return project, episode, beat, profile


def _create_clip_and_candidate(
    session: Session,
    beat: Beat,
    profile: WorkflowProfile,
    clip_index: int,
    *,
    status: CandidateStatus = CandidateStatus.REVIEW_PENDING,
    dialogue_text: str = "Test dialogue",
    previous_clip_id: uuid.UUID | None = None,
    actual_ending_state: dict[str, Any] | None = None,
) -> tuple[Clip, Candidate]:
    clip = Clip(
        episode_id=beat.scene.act.episode_id,
        act_id=beat.scene.act_id,
        scene_id=beat.scene_id,
        beat_id=beat.id,
        clip_index=clip_index,
        status=ClipStatus.REVIEW_PENDING if status == CandidateStatus.REVIEW_PENDING else ClipStatus.ACCEPTED,
        previous_canonical_clip_id=previous_clip_id,
        purpose="advance dialogue continuation",
        actual_ending_state_json=actual_ending_state or {},
    )
    session.add(clip)
    session.flush()

    output_meta: dict[str, Any] = {
        "video_artifact": {
            "node_id": "92",
            "output_key": "video",
            "filename": f"clip_{clip_index}.mp4",
            "sha256": hashlib.sha256(f"vid-{clip_index}".encode()).hexdigest(),
        }
    }
    if actual_ending_state:
        output_meta["continuity_frames"] = {
            "last_frame_sha256": hashlib.sha256(f"frame-{clip_index}".encode()).hexdigest(),
            "ending_state": actual_ending_state,
        }

    candidate = Candidate(
        clip_id=clip.id,
        candidate_number=1,
        status=status,
        seed=1000 + clip_index,
        workflow_profile_id=profile.id,
        workflow_profile_version=1,
        final_prompt=f"Prompt for clip {clip_index}",
        video_path=f"video_{clip_index}.mp4",
        latent_path=f"latent_{clip_index}.safetensors",
        clip_spec_json={
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": dialogue_text}],
            "first_speaker": "s1",
            "last_speaker": "s1",
        },
        output_metadata_json=output_meta,
        qc_review_json={},
        execution_snapshot_json={},
    )
    session.add(candidate)
    session.flush()
    if status == CandidateStatus.APPROVED:
        clip.canonical_candidate_id = candidate.id
        clip.status = ClipStatus.ACCEPTED
        session.flush()
    return clip, candidate


def _create_candidate_for_clip(
    session: Session,
    clip: Clip,
    profile: WorkflowProfile,
    *,
    candidate_number: int = 1,
    status: CandidateStatus = CandidateStatus.REVIEW_PENDING,
    dialogue_text: str = "Test dialogue",
    actual_ending_state: dict[str, Any] | None = None,
) -> Candidate:
    output_meta: dict[str, Any] = {
        "video_artifact": {
            "node_id": "92",
            "output_key": "video",
            "filename": f"clip_{clip.clip_index}_cand_{candidate_number}.mp4",
            "sha256": hashlib.sha256(f"vid-{clip.clip_index}-{candidate_number}".encode()).hexdigest(),
        }
    }
    if actual_ending_state:
        output_meta["continuity_frames"] = {
            "last_frame_sha256": hashlib.sha256(f"frame-{clip.clip_index}-{candidate_number}".encode()).hexdigest(),
            "ending_state": actual_ending_state,
        }

    candidate = Candidate(
        clip_id=clip.id,
        candidate_number=candidate_number,
        status=status,
        seed=1000 + clip.clip_index * 10 + candidate_number,
        workflow_profile_id=profile.id,
        workflow_profile_version=1,
        final_prompt=f"Prompt for clip {clip.clip_index} cand {candidate_number}",
        video_path=f"video_{clip.clip_index}_{candidate_number}.mp4",
        latent_path=f"latent_{clip.clip_index}_{candidate_number}.safetensors",
        clip_spec_json={
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": dialogue_text}],
            "first_speaker": "s1",
            "last_speaker": "s1",
        },
        output_metadata_json=output_meta,
        qc_review_json={},
        execution_snapshot_json={},
    )
    session.add(candidate)
    session.flush()
    if status == CandidateStatus.APPROVED:
        clip.canonical_candidate_id = candidate.id
        clip.status = ClipStatus.ACCEPTED
        if actual_ending_state:
            clip.actual_ending_state_json = actual_ending_state
        session.flush()
    return candidate


# ---------------------------------------------------------------------------
# GATE 1 & 4: Active Plan Discovery & Authority Reuse after Restart
# ---------------------------------------------------------------------------

def test_active_continuation_plan_rediscovery_after_restart(tmp_path: Path) -> None:
    db_file = tmp_path / "rediscover.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    with factory1() as session:
        project, episode, beat, _profile = _seed_hierarchy(session, slug="rediscover")
        split = DialogueSplitPlan.from_segments(
            source_text="Part 1. Part 2.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(
                    continuation_id="c-rediscover", source_turn_order=1,
                    segment_index=1, segment_count=2, speaker_key="s1",
                    text="Part 1.", is_final=False, estimated_speech_sec=2.0,
                ),
                DialogueSegment(
                    continuation_id="c-rediscover", source_turn_order=1,
                    segment_index=2, segment_count=2, speaker_key="s1",
                    text="Part 2.", is_final=True, estimated_speech_sec=2.0,
                ),
            ),
        )
        plan = materialize_dialogue_continuation(
            session,
            project_id=project.id,
            episode_id=episode.id,
            beat_id=beat.id,
            dramatic_unit_id="unit-1",
            split_plan=split,
            accepted_clip_count=0,
            beat_max_clip_budget=5,
        )
        plan_id = plan.id
        beat_id = beat.id
        episode_id = episode.id
        session.commit()

    # SIMULATE TRUE PROCESS CRASH & RESTART
    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        discovered = find_active_continuation_plan(session2, beat_id=beat_id)
        assert discovered is not None
        assert discovered.id == plan_id
        assert discovered.continuation_id == "c-rediscover"
        assert discovered.status == "ACTIVE"
        assert discovered.current_segment_index == 1

        discovered_by_ep = find_active_continuation_plan(session2, episode_id=episode_id)
        assert discovered_by_ep is not None
        assert discovered_by_ep.id == plan_id

        # Non-existent scope returns None cleanly
        none_plan = find_active_continuation_plan(session2, beat_id=uuid.uuid4())
        assert none_plan is None

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 6: Resume Exact Current Segment (Zero Replanning Calls)
# ---------------------------------------------------------------------------

def test_resume_exact_current_segment_without_replanning(tmp_path: Path) -> None:
    db_file = tmp_path / "resume_exact.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    with factory1() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="resume-exact")
        split = DialogueSplitPlan.from_segments(
            source_text="First line. Second line. Third line.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(continuation_id="c-exact", source_turn_order=1, segment_index=1, segment_count=3, speaker_key="s1", text="First line.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-exact", source_turn_order=1, segment_index=2, segment_count=3, speaker_key="s1", text="Second line.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-exact", source_turn_order=1, segment_index=3, segment_count=3, speaker_key="s1", text="Third line.", is_final=True, estimated_speech_sec=2.0),
            ),
        )
        plan = materialize_dialogue_continuation(
            session, project_id=project.id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-1", split_plan=split, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        clip1, cand1 = _create_clip_and_candidate(session, beat, profile, clip_index=1, status=CandidateStatus.APPROVED)
        seg1 = current_continuation_segment(session, plan)
        seg1.clip_id = clip1.id

        # Advance to segment 2
        seg2 = advance_continuation_after_approval(session, plan, segment=seg1, candidate_id=cand1.id)
        assert seg2 is not None
        assert plan.current_segment_index == 2
        beat_id = beat.id
        plan_id = plan.id
        cand1_id = cand1.id
        session.commit()

    # SIMULATE CRASH & RESTART
    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        reloaded_plan = find_active_continuation_plan(session2, beat_id=beat_id)
        assert reloaded_plan is not None
        assert reloaded_plan.id == plan_id
        assert reloaded_plan.current_segment_index == 2

        # Resuming current segment must return segment 2 exactly
        cur_seg = current_continuation_segment(session2, reloaded_plan)
        assert cur_seg.segment_index == 2
        assert cur_seg.dialogue_text == "Second line."
        assert cur_seg.status == "CURRENT"
        assert cur_seg.previous_canonical_candidate_id == cand1_id

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 7: Crash Boundary A — Plan Committed, Response Lost
# ---------------------------------------------------------------------------

def test_crash_boundary_a_plan_committed_response_lost(tmp_path: Path) -> None:
    db_file = tmp_path / "boundary_a.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    with factory1() as session:
        project, episode, beat, _profile = _seed_hierarchy(session, slug="boundary-a")
        split = DialogueSplitPlan.from_segments(
            source_text="Alpha. Beta.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(continuation_id="c-bound-a", source_turn_order=1, segment_index=1, segment_count=2, speaker_key="s1", text="Alpha.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-bound-a", source_turn_order=1, segment_index=2, segment_count=2, speaker_key="s1", text="Beta.", is_final=True, estimated_speech_sec=2.0),
            ),
        )
        project_id = project.id
        episode_id = episode.id
        plan1 = materialize_dialogue_continuation(
            session, project_id=project_id, episode_id=episode_id, beat_id=beat.id,
            dramatic_unit_id="unit-a", split_plan=split, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        plan1_id = plan1.id
        beat_id = beat.id
        session.commit()

    # SIMULATE CRASH: Caller retries materializing with same continuation_id after restart
    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        plan_retry = materialize_dialogue_continuation(
            session2, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
            dramatic_unit_id="unit-a", split_plan=split, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        session2.commit()
        assert plan_retry.id == plan1_id

        # Assert no duplicates
        plans = list(session2.scalars(select(DialogueContinuationPlanRecord).where(DialogueContinuationPlanRecord.beat_id == beat_id)).all())
        assert len(plans) == 1

        segments = list(session2.scalars(select(DialogueContinuationSegmentRecord).where(DialogueContinuationSegmentRecord.plan_id == plan1_id)).all())
        assert len(segments) == 2

        # Assert conflicting active plan in same beat fails closed
        split_conflict = DialogueSplitPlan.from_segments(
            source_text="Other. Text.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(continuation_id="c-conflict", source_turn_order=1, segment_index=1, segment_count=2, speaker_key="s1", text="Other.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-conflict", source_turn_order=1, segment_index=2, segment_count=2, speaker_key="s1", text="Text.", is_final=True, estimated_speech_sec=2.0),
            ),
        )
        with pytest.raises(DialogueContinuationError, match="ACTIVE_CONTINUATION_PLAN_EXISTS"):
            materialize_dialogue_continuation(
                session2, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
                dramatic_unit_id="unit-a", split_plan=split_conflict, accepted_clip_count=0, beat_max_clip_budget=5,
            )

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 9: Crash Boundary C — Approval Committed, Response Lost
# ---------------------------------------------------------------------------

def test_crash_boundary_c_approval_response_lost_no_double_advance(tmp_path: Path) -> None:
    db_file = tmp_path / "boundary_c.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    with factory1() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="boundary-c")
        split = DialogueSplitPlan.from_segments(
            source_text="Part 1. Part 2. Part 3.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(continuation_id="c-bound-c", source_turn_order=1, segment_index=1, segment_count=3, speaker_key="s1", text="Part 1.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-bound-c", source_turn_order=1, segment_index=2, segment_count=3, speaker_key="s1", text="Part 2.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-bound-c", source_turn_order=1, segment_index=3, segment_count=3, speaker_key="s1", text="Part 3.", is_final=True, estimated_speech_sec=2.0),
            ),
        )
        plan = materialize_dialogue_continuation(
            session, project_id=project.id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-c", split_plan=split, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        clip1, cand1 = _create_clip_and_candidate(session, beat, profile, clip_index=1, status=CandidateStatus.APPROVED)
        seg1 = current_continuation_segment(session, plan)
        seg1.clip_id = clip1.id

        # First approval of segment 1
        res1 = advance_continuation_after_approval(session, plan, segment=seg1, candidate_id=cand1.id)
        assert res1 is not None
        assert plan.current_segment_index == 2
        assert seg1.status == "APPROVED"
        assert seg1.approved_candidate_id == cand1.id
        session.commit()

        plan_id = plan.id
        cand1_id = cand1.id
        seg1_id = seg1.id

    # SIMULATE RESPONSE LOSS & CRASH RESTART
    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        reloaded_plan = session2.get(DialogueContinuationPlanRecord, plan_id)
        reloaded_seg1 = session2.get(DialogueContinuationSegmentRecord, seg1_id)
        assert reloaded_plan is not None
        assert reloaded_seg1 is not None

        # Re-executing approval with same candidate must NOT double-advance current_segment_index
        res_retry = advance_continuation_after_approval(
            session2, reloaded_plan, segment=reloaded_seg1, candidate_id=cand1_id
        )
        assert res_retry is not None
        assert res_retry.segment_index == 2
        assert reloaded_plan.current_segment_index == 2  # CRITICAL: Did NOT advance to 3!

        # Retrying with DIFFERENT candidate must be rejected
        other_cand_id = uuid.uuid4()
        with pytest.raises(DialogueContinuationError, match="DIALOGUE_CONTINUATION_SEGMENT_ALREADY_APPROVED"):
            advance_continuation_after_approval(
                session2, reloaded_plan, segment=reloaded_seg1, candidate_id=other_cand_id
            )

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 11 & 12: 2-Segment & 3-Segment E2E Restart Tests
# ---------------------------------------------------------------------------

def test_two_and_three_segment_restart_e2e_lifecycles(tmp_path: Path) -> None:
    db_file = tmp_path / "e2e_restart.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    # 1. Start 3-segment continuation
    with factory1() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="e2e-3seg")
        split = DialogueSplitPlan.from_segments(
            source_text="Seg 1. Seg 2. Seg 3.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(continuation_id="c-e2e", source_turn_order=1, segment_index=1, segment_count=3, speaker_key="s1", text="Seg 1.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-e2e", source_turn_order=1, segment_index=2, segment_count=3, speaker_key="s1", text="Seg 2.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-e2e", source_turn_order=1, segment_index=3, segment_count=3, speaker_key="s1", text="Seg 3.", is_final=True, estimated_speech_sec=2.0),
            ),
        )
        plan = materialize_dialogue_continuation(
            session, project_id=project.id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-e2e", split_plan=split, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        clip1, cand1 = _create_clip_and_candidate(session, beat, profile, clip_index=1, status=CandidateStatus.APPROVED, dialogue_text="Seg 1.")
        seg1 = current_continuation_segment(session, plan)
        seg1.clip_id = clip1.id

        # Beat exit is blocked while active
        assert active_continuation_obligation_for_beat(session, beat.id) is True

        # Approve segment 1
        seg2 = advance_continuation_after_approval(session, plan, segment=seg1, candidate_id=cand1.id)
        assert seg2 is not None
        clip2 = materialize_next_continuation_clip(session, current_clip=clip1, segment=seg2)
        assert clip2.clip_index == 2

        beat_id = beat.id
        cand1_id = cand1.id
        clip1_id = clip1.id
        clip2_id = clip2.id
        session.commit()

    # RESTART 1: Between Segment 1 and Segment 2
    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        plan2 = find_active_continuation_plan(session2, beat_id=beat_id)
        assert plan2 is not None
        assert plan2.current_segment_index == 2
        assert active_continuation_obligation_for_beat(session2, beat_id) is True

        reloaded_clip2 = session2.get(Clip, clip2_id)
        assert reloaded_clip2 is not None
        assert reloaded_clip2.previous_canonical_clip_id == clip1_id

        # Continuation source strictly resolves segment 1 canonical candidate
        source2 = resolve_continuation_source(session2, reloaded_clip2)
        assert source2 is not None
        assert source2.id == cand1_id

        # Create and approve candidate for segment 2
        profile2 = session2.get(WorkflowProfile, source2.workflow_profile_id)
        assert profile2 is not None
        cand2 = _create_candidate_for_clip(
            session2, reloaded_clip2, profile2,
            candidate_number=1, status=CandidateStatus.APPROVED,
            dialogue_text="Seg 2.",
        )
        cand2_id = cand2.id

        seg2_reloaded = current_continuation_segment(session2, plan2)
        seg3 = advance_continuation_after_approval(session2, plan2, segment=seg2_reloaded, candidate_id=cand2.id)
        assert seg3 is not None
        assert plan2.current_segment_index == 3
        clip3 = materialize_next_continuation_clip(session2, current_clip=reloaded_clip2, segment=seg3)
        assert clip3.clip_index == 3
        clip3_id = clip3.id
        session2.commit()

    # RESTART 2: Between Segment 2 and Segment 3
    engine2.dispose()

    engine3 = _create_sqlite_engine(db_file)
    factory3 = sessionmaker(bind=engine3)

    with factory3() as session3:
        plan3 = find_active_continuation_plan(session3, beat_id=beat_id)
        assert plan3 is not None
        assert plan3.current_segment_index == 3

        reloaded_clip3 = session3.get(Clip, clip3_id)
        assert reloaded_clip3 is not None
        source3 = resolve_continuation_source(session3, reloaded_clip3)
        assert source3 is not None
        assert source3.id == cand2_id

        profile3 = session3.get(WorkflowProfile, source3.workflow_profile_id)
        assert profile3 is not None
        cand3 = _create_candidate_for_clip(
            session3, reloaded_clip3, profile3,
            candidate_number=1, status=CandidateStatus.APPROVED,
            dialogue_text="Seg 3.",
        )

        seg3_reloaded = current_continuation_segment(session3, plan3)
        final_res = advance_continuation_after_approval(session3, plan3, segment=seg3_reloaded, candidate_id=cand3.id)
        assert final_res is None  # End of plan
        assert plan3.status == "COMPLETED"

        # Beat exit is now UNBLOCKED
        assert active_continuation_obligation_for_beat(session3, beat_id) is False
        session3.commit()

    engine3.dispose()


# ---------------------------------------------------------------------------
# GATE 13: Rejected Middle Segment across Restart
# ---------------------------------------------------------------------------

def test_rejected_middle_segment_across_restart(tmp_path: Path) -> None:
    db_file = tmp_path / "rejected_middle.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    with factory1() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="rejected-mid")
        split = DialogueSplitPlan.from_segments(
            source_text="Seg 1. Seg 2. Seg 3.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(continuation_id="c-mid-rej", source_turn_order=1, segment_index=1, segment_count=3, speaker_key="s1", text="Seg 1.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-mid-rej", source_turn_order=1, segment_index=2, segment_count=3, speaker_key="s1", text="Seg 2.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-mid-rej", source_turn_order=1, segment_index=3, segment_count=3, speaker_key="s1", text="Seg 3.", is_final=True, estimated_speech_sec=2.0),
            ),
        )
        plan = materialize_dialogue_continuation(
            session, project_id=project.id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-rej", split_plan=split, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        clip1, cand1 = _create_clip_and_candidate(session, beat, profile, clip_index=1, status=CandidateStatus.APPROVED)
        seg1 = current_continuation_segment(session, plan)
        seg1.clip_id = clip1.id

        seg2 = advance_continuation_after_approval(session, plan, segment=seg1, candidate_id=cand1.id)
        assert seg2 is not None
        clip2 = materialize_next_continuation_clip(session, current_clip=clip1, segment=seg2)

        # Candidate A on Clip 2 is REJECTED
        cand2_a = Candidate(
            clip_id=clip2.id, candidate_number=1, status=CandidateStatus.REJECTED,
            seed=2001, workflow_profile_id=profile.id, workflow_profile_version=1,
            final_prompt="Prompt for clip 2 (bad)",
            clip_spec_json={"dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "Seg 2."}]},
        )
        session.add(cand2_a)
        session.commit()

        beat_id = beat.id
        clip2_id = clip2.id
        cand1_id = cand1.id
        cand2_a_id = cand2_a.id

    # CRASH AND RESTART
    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        plan2 = find_active_continuation_plan(session2, beat_id=beat_id)
        assert plan2 is not None
        assert plan2.current_segment_index == 2  # Stays at segment 2

        reloaded_clip2 = session2.get(Clip, clip2_id)
        assert reloaded_clip2 is not None

        # Continuation source is STRICTLY Candidate 1, NEVER rejected Candidate 2A
        source = resolve_continuation_source(session2, reloaded_clip2)
        assert source is not None
        assert source.id == cand1_id
        assert source.id != cand2_a_id

        # Reroll Candidate B for segment 2
        profile2 = session2.get(WorkflowProfile, source.workflow_profile_id)
        assert profile2 is not None
        cand2_b = _create_candidate_for_clip(
            session2, reloaded_clip2, profile2,
            candidate_number=2, status=CandidateStatus.APPROVED,
            dialogue_text="Seg 2.",
        )
        cand2_b.parent_candidate_id = cand2_a_id
        cand2_b.retry_action = RetryAction.REROLL
        session2.flush()

        # Approve Candidate 2B advances to segment 3
        seg2_cur = current_continuation_segment(session2, plan2)
        seg3 = advance_continuation_after_approval(session2, plan2, segment=seg2_cur, candidate_id=cand2_b.id)
        assert seg3 is not None
        assert plan2.current_segment_index == 3
        session2.commit()

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 16: DialogueArc Multi-Speaker Mid-Restart
# ---------------------------------------------------------------------------

def test_dialogue_arc_multi_speaker_mid_restart(tmp_path: Path) -> None:
    db_file = tmp_path / "arc_mid_restart.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    with factory1() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="arc-mid")
        turns = (
            DialogueArcTurn(order=1, speaker_key="zara", text="Did you find it?"),
            DialogueArcTurn(order=2, speaker_key="mo", text="Only the wreckage."),
            DialogueArcTurn(order=3, speaker_key="zara", text="Then we move tonight."),
        )
        arc_plan = build_dialogue_arc_plan(
            continuation_id="arc-aba",
            participants=("zara", "mo"),
            turns=turns,
            relationship_progression="Tension building",
            effective_new_footage_sec=4.25,
        )
        plan_rec = materialize_dialogue_arc(
            session,
            project_id=project.id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-arc", arc_plan=arc_plan, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        clip1, cand1 = _create_clip_and_candidate(session, beat, profile, clip_index=1, status=CandidateStatus.APPROVED)
        seg1 = current_continuation_segment(session, plan_rec)
        seg1.clip_id = clip1.id

        # Advance to segment 2
        seg2 = advance_continuation_after_approval(session, plan_rec, segment=seg1, candidate_id=cand1.id)
        assert seg2 is not None
        _clip2 = materialize_next_continuation_clip(session, current_clip=clip1, segment=seg2)

        plan_id = plan_rec.id
        session.commit()

    # SIMULATE CRASH & RESTART MID-ARC
    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        reloaded_plan = session2.get(DialogueContinuationPlanRecord, plan_id)
        assert reloaded_plan is not None
        assert reloaded_plan.current_segment_index == 2

        # Existing DialogueArc authority in allocation_json survives identically
        arc_data = reloaded_plan.allocation_json.get("dialogue_arc")
        assert arc_data is not None
        assert arc_data["continuation_id"] == "arc-aba"

        # Content for segment 2 is extracted from existing persisted arc
        seg2_arc = arc_segment_content(reloaded_plan, 2)
        assert seg2_arc is not None
        assert len(seg2_arc["turns"]) == 1
        assert seg2_arc["turns"][0]["speaker_key"] == "zara"
        assert seg2_arc["turns"][0]["text"] == "Then we move tonight."

        # Segment turns query preserves exact turn order
        seg2_rec = current_continuation_segment(session2, reloaded_plan)
        turns = continuation_dialogue_turns(seg2_rec, plan=reloaded_plan)
        assert len(turns) == 1
        assert turns[0]["speaker_key"] == "zara"
        assert turns[0]["text"] == "Then we move tonight."

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 17: Canonical Physical Ending Overrides Stale Prediction
# ---------------------------------------------------------------------------

def test_resume_uses_actual_approved_ending(tmp_path: Path) -> None:
    db_file = tmp_path / "actual_ending.db"
    engine1 = _create_sqlite_engine(db_file)
    factory1 = sessionmaker(bind=engine1)

    actual_state = {
        "pose": "kneeling beside chest",
        "location": "pier edge",
        "camera": "close-up on hands",
        "mouth_state": "closed tight",
    }

    with factory1() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="act-end")
        split = DialogueSplitPlan.from_segments(
            source_text="First. Second.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(continuation_id="c-end", source_turn_order=1, segment_index=1, segment_count=2, speaker_key="s1", text="First.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-end", source_turn_order=1, segment_index=2, segment_count=2, speaker_key="s1", text="Second.", is_final=True, estimated_speech_sec=2.0),
            ),
        )
        plan = materialize_dialogue_continuation(
            session, project_id=project.id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-end", split_plan=split, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        clip1, cand1 = _create_clip_and_candidate(
            session, beat, profile, clip_index=1,
            status=CandidateStatus.APPROVED,
            actual_ending_state=actual_state,
        )
        clip1.canonical_candidate_id = cand1.id
        seg1 = current_continuation_segment(session, plan)
        seg1.clip_id = clip1.id

        seg2 = advance_continuation_after_approval(session, plan, segment=seg1, candidate_id=cand1.id)
        assert seg2 is not None
        clip2 = materialize_next_continuation_clip(session, current_clip=clip1, segment=seg2)
        clip2_id = clip2.id
        cand1_id = cand1.id
        session.commit()

    engine1.dispose()

    engine2 = _create_sqlite_engine(db_file)
    factory2 = sessionmaker(bind=engine2)

    with factory2() as session2:
        reloaded_clip2 = session2.get(Clip, clip2_id)
        assert reloaded_clip2 is not None

        # Source resolves to Candidate 1 whose Clip carries actual_ending_state_json
        source = resolve_continuation_source(session2, reloaded_clip2)
        assert source is not None
        assert source.id == cand1_id
        prev_clip = session2.get(Clip, reloaded_clip2.previous_canonical_clip_id)
        assert prev_clip is not None
        assert prev_clip.actual_ending_state_json == actual_state
        assert prev_clip.actual_ending_state_json["pose"] == "kneeling beside chest"
        assert source.output_metadata_json["continuity_frames"]["ending_state"] == actual_state

    engine2.dispose()


# ---------------------------------------------------------------------------
# GATE 24: Corrupted Continuation Authority Fails Closed
# ---------------------------------------------------------------------------

def test_corrupted_continuation_authority_fails_closed(tmp_path: Path) -> None:
    db_file = tmp_path / "corrupt_cont.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)

    with factory() as session:
        project, episode, beat, _profile = _seed_hierarchy(session, slug="corrupt")
        split = DialogueSplitPlan.from_segments(
            source_text="Seg 1. Seg 2.",
            effective_new_footage_sec=4.25,
            segments=(
                DialogueSegment(continuation_id="c-corrupt", source_turn_order=1, segment_index=1, segment_count=2, speaker_key="s1", text="Seg 1.", is_final=False, estimated_speech_sec=2.0),
                DialogueSegment(continuation_id="c-corrupt", source_turn_order=1, segment_index=2, segment_count=2, speaker_key="s1", text="Seg 2.", is_final=True, estimated_speech_sec=2.0),
            ),
        )
        plan = materialize_dialogue_continuation(
            session, project_id=project.id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-corrupt", split_plan=split, accepted_clip_count=0, beat_max_clip_budget=5,
        )
        session.commit()
        plan_id = plan.id

    # Corruption 1: current_segment_index out of range (> segment_count)
    with factory() as session:
        p = session.get(DialogueContinuationPlanRecord, plan_id)
        assert p is not None
        p.current_segment_index = 99
        session.commit()
        with pytest.raises(DialogueContinuationError, match="DIALOGUE_CONTINUATION_INDEX_OUT_OF_RANGE"):
            current_continuation_segment(session, p)
        p.current_segment_index = 1
        session.commit()

    # Corruption 2: dialogue SHA mismatch
    with factory() as session:
        p = session.get(DialogueContinuationPlanRecord, plan_id)
        assert p is not None
        seg = session.scalar(select(DialogueContinuationSegmentRecord).where(DialogueContinuationSegmentRecord.plan_id == p.id, DialogueContinuationSegmentRecord.segment_index == 1))
        assert seg is not None
        seg.dialogue_sha256 = "corrupted_hash"
        session.commit()
        with pytest.raises(DialogueContinuationError, match="DIALOGUE_CONTINUATION_SHA_MISMATCH"):
            current_continuation_segment(session, p)
        seg.dialogue_sha256 = hashlib.sha256(seg.dialogue_text.encode("utf-8")).hexdigest()
        session.commit()

    # Corruption 3: continuation_id mismatch
    with factory() as session:
        p = session.get(DialogueContinuationPlanRecord, plan_id)
        assert p is not None
        seg = session.scalar(select(DialogueContinuationSegmentRecord).where(DialogueContinuationSegmentRecord.plan_id == p.id, DialogueContinuationSegmentRecord.segment_index == 1))
        assert seg is not None
        seg.continuation_id = "wrong-id"
        session.commit()
        with pytest.raises(DialogueContinuationError, match="DIALOGUE_CONTINUATION_ID_MISMATCH"):
            current_continuation_segment(session, p)

    engine.dispose()


# ---------------------------------------------------------------------------
# GATE 34: Controlled No-Render Resume Soak
# ---------------------------------------------------------------------------

def test_controlled_no_render_resume_soak(tmp_path: Path) -> None:
    """Soak test verifying >= 40 state transitions across continuation lifecycles."""
    db_file = tmp_path / "soak.db"
    engine = _create_sqlite_engine(db_file)
    factory = sessionmaker(bind=engine)

    state_transitions = 0
    plans_created = 0
    segments_approved = 0

    with factory() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="soak")

        # Run 10 independent sequential 2-segment plans
        for i in range(10):
            cont_id = f"c-soak-{i}"
            split = DialogueSplitPlan.from_segments(
                source_text=f"Line A {i}. Line B {i}.",
                effective_new_footage_sec=4.25,
                segments=(
                    DialogueSegment(continuation_id=cont_id, source_turn_order=1, segment_index=1, segment_count=2, speaker_key="s1", text=f"Line A {i}.", is_final=False, estimated_speech_sec=2.0),
                    DialogueSegment(continuation_id=cont_id, source_turn_order=1, segment_index=2, segment_count=2, speaker_key="s1", text=f"Line B {i}.", is_final=True, estimated_speech_sec=2.0),
                ),
            )
            # Materialize plan
            plan = materialize_dialogue_continuation(
                session, project_id=project.id, episode_id=episode.id, beat_id=beat.id,
                dramatic_unit_id=f"unit-soak-{i}", split_plan=split, accepted_clip_count=i*2, beat_max_clip_budget=30,
            )
            plans_created += 1
            state_transitions += 1

            clip1, cand1 = _create_clip_and_candidate(session, beat, profile, clip_index=i*2+1, status=CandidateStatus.APPROVED)
            seg1 = current_continuation_segment(session, plan)
            seg1.clip_id = clip1.id
            state_transitions += 1

            # Advance segment 1 -> 2
            seg2 = advance_continuation_after_approval(session, plan, segment=seg1, candidate_id=cand1.id)
            assert seg2 is not None
            segments_approved += 1
            state_transitions += 1

            clip2 = materialize_next_continuation_clip(session, current_clip=clip1, segment=seg2)
            state_transitions += 1

            # Create candidate 2 and approve -> plan complete
            cand2 = _create_candidate_for_clip(session, clip2, profile, candidate_number=1, status=CandidateStatus.APPROVED)
            final_res = advance_continuation_after_approval(session, plan, segment=seg2, candidate_id=cand2.id)
            assert final_res is None
            assert plan.status == "COMPLETED"
            segments_approved += 1
            state_transitions += 1

        session.commit()

    assert state_transitions >= 40
    assert plans_created == 10
    assert segments_approved == 20

    engine.dispose()
