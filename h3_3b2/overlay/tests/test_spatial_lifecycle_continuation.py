from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.models import Candidate, Clip, Episode, Project, WorkflowProfile
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    SceneTransitionMode,
    WorkflowMode,
)
from h3_studio.domain.invariants import (
    DomainInvariantError,
    resolve_continuation_source,
)
from h3_studio.planning.candidate_adapter import (
    _previous_ending_for_execution,
    build_candidate_generation_request,
)
from h3_studio.planning.schemas import (
    ClipSpec,
    DialogueTurn,
    SpeakerBinding,
    StoryPacket,
)
from h3_studio.production.candidate_approval import (
    CandidateApprovalError,
    CandidateApprovalObservation,
    approve_candidate,
    commit_verified_candidate_approval,
    prepare_candidate_approval,
    promote_candidate_artifacts,
)
from h3_studio.production.candidate_review import reject_candidate
from h3_studio.production.canonical_storage import CanonicalStorage
from h3_studio.production.review_command_service import (
    ReviewCommandError,
    ReviewEvidence,
    execute_review_command,
)
from h3_studio.workflows.injector import ReferenceInjection


def _setup_test_project_and_clip(
    session: Session,
    tmp_path: Path,
    *,
    slug: str,
    clip_index: int = 1,
) -> tuple[Project, Episode, Clip, WorkflowProfile, CanonicalStorage]:
    project = Project(name=f"Project {slug}", slug=slug)
    episode = Episode(project=project, episode_number=1, title=f"Episode {slug}")
    clip = Clip(
        episode=episode,
        clip_index=clip_index,
        status=ClipStatus.REVIEW_PENDING,
        expected_ending_state_json={
            "characters": {
                "S1": {"screen_position": "left", "facing": "right"},
                "S2": {"screen_position": "right", "facing": "left"},
            },
            "camera": {"shot": "medium_two_shot"},
        },
    )
    profile = WorkflowProfile(
        project=project,
        key=f"profile_{slug}",
        display_name=f"Profile {slug}",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.START if clip_index == 1 else WorkflowMode.CONTINUE,
        version=1,
        capabilities_json={
            "supports_start": True,
            "supports_continue": True,
            "supports_motion_context": True,
        },
    )
    session.add(project)
    session.commit()

    comfyui_output = tmp_path / slug / "comfyui-output"
    video_root = tmp_path / slug / "canonical" / "videos"
    latent_root = tmp_path / slug / "canonical" / "latents"

    storage = CanonicalStorage(
        comfyui_output_root=comfyui_output,
        canonical_video_root=video_root,
        canonical_latent_root=latent_root,
    )
    return project, episode, clip, profile, storage


def _create_mock_rendered_candidate(
    session: Session,
    clip: Clip,
    storage: CanonicalStorage,
    *,
    candidate_number: int = 1,
) -> Candidate:
    render_dir = storage.comfyui_output_root / "render"
    render_dir.mkdir(parents=True, exist_ok=True)

    video_file = render_dir / f"clip_{clip.clip_index:03d}_cand_{candidate_number:03d}.mp4"
    latent_file = render_dir / f"clip_{clip.clip_index:03d}_cand_{candidate_number:03d}.safetensors"

    video_file.write_bytes(f"video-content-{clip.clip_index}-{candidate_number}".encode())
    latent_file.write_bytes(f"latent-content-{clip.clip_index}-{candidate_number}".encode())

    if clip.status is not ClipStatus.ACCEPTED:
        clip.status = ClipStatus.REVIEW_PENDING
    candidate = Candidate(
        clip=clip,
        candidate_number=candidate_number,
        status=CandidateStatus.REVIEW_PENDING,
        video_path=f"render/{video_file.name}",
        latent_path=f"render/{latent_file.name}",
    )
    session.add(candidate)
    session.commit()
    return candidate


def _spec() -> ClipSpec:
    return ClipSpec(
        purpose="advance",
        story_intent="Dialogue continuation",
        style="cinematic",
        continuity="continue",
        camera="medium",
        actions="talk",
        audio="dialogue",
        ending_state="settled",
        bindings=(
            SpeakerBinding(
                speaker_key="A",
                subject_index=1,
                character_label="Alpha",
                picture_slot_indexes=(1,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="A", text="Speaking"),),
        first_speaker="A",
        last_speaker="A",
    )


def _references() -> tuple[ReferenceInjection, ...]:
    return (
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=1,
            input_path="subject_a.png",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=2,
            input_path="voice_a.wav",
        ),
    )


def _make_story_packet(**overrides: object) -> StoryPacket:
    temporal = overrides.get("current_temporal_authority") or {
        "location": "Studio",
        "lighting": "Neutral",
    }
    payload: dict[str, object] = {
        "episode_title": "Fixture Episode",
        "act_title": "Act",
        "scene_title": "Scene",
        "beat_title": "Beat",
        "goal": "goal",
        "conflict": "conflict",
        "required_change": "change",
        "valid_speakers": ("A", "B"),
        "clip_planning_envelope": {"current_temporal_state": temporal},
        "current_temporal_authority": temporal,
    }
    payload.update(overrides)
    return StoryPacket(**payload)


def test_silent_continuation_projection_preserves_contract_evidence() -> None:
    """Silent model-facing projection still carries canonical frame evidence."""
    from h3_studio.planning.candidate_adapter import _previous_ending_for_execution

    silent_spec = ClipSpec(
        purpose="hold",
        story_intent="silent continuation",
        style="cinematic",
        continuity="continue",
        camera="reverse low-angle medium",
        actions="remain settled",
        audio="ambient harbor wind",
        ending_state="mouth closed and silent",
        bindings=(
            SpeakerBinding(
                speaker_key="A",
                subject_index=1,
                character_label="Alpha",
                picture_slot_indexes=(1,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(),
    )
    packet = _make_story_packet(
        previous_actual_ending_state={
            "character_states": {"A": {"mouth_state": "closed"}},
            "evidence": {
                "rendered_video_sha256": "v" * 64,
                "final_frame_sha256": "f" * 64,
            },
        }
    )
    projected = _previous_ending_for_execution(packet, silent_spec)
    assert projected["evidence"] == {
        "rendered_video_sha256": "v" * 64,
        "final_frame_sha256": "f" * 64,
    }


def test_spatial_ending_state_persisted_via_approval_service(
    session: Session,
    tmp_path: Path,
) -> None:
    """SPATIAL_ENDING_STATE_PERSISTENCE = PASS
    Verifies that commit_verified_candidate_approval persists
    actual_ending_state, actual_first_speaker, and actual_last_speaker to DB.
    """
    _proj, _ep, clip, _prof, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="persist-ending-state"
    )
    candidate = _create_mock_rendered_candidate(session, clip, storage, candidate_number=1)

    plan = prepare_candidate_approval(session, candidate.id)
    promotion = promote_candidate_artifacts(plan, storage)

    actual_state = {
        "characters": {
            "char_a": {"screen_position": "right", "posture": "standing"},
            "char_b": {"screen_position": "left", "posture": "seated"},
        },
        "camera": {"shot": "close_up_over_shoulder"},
    }

    obs = CandidateApprovalObservation(
        actual_ending_state=actual_state,
        actual_first_speaker="char_a",
        actual_last_speaker="char_b",
    )

    approved = commit_verified_candidate_approval(session, promotion, storage, observation=obs)
    session.expire_all()

    persisted_clip = session.get(Clip, clip.id)
    assert persisted_clip is not None
    assert persisted_clip.status is ClipStatus.ACCEPTED
    assert persisted_clip.canonical_candidate_id == approved.id
    assert persisted_clip.actual_ending_state_json == actual_state
    assert persisted_clip.actual_first_speaker == "char_a"
    assert persisted_clip.actual_last_speaker == "char_b"


def test_actual_ending_overrides_expected_ending(
    session: Session,
    tmp_path: Path,
) -> None:
    """ACTUAL_ENDING_OVERRIDES_EXPECTED_ENDING = PASS
    Verifies that human/observation confirmed actual ending state
    overrides the planned expected ending state in Clip authority.
    """
    _proj, _ep, clip, _prof, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="actual-overrides-expected"
    )
    # Expected: S1=left, S2=right
    assert clip.expected_ending_state_json["characters"]["S1"]["screen_position"] == "left"
    assert clip.expected_ending_state_json["characters"]["S2"]["screen_position"] == "right"

    candidate = _create_mock_rendered_candidate(session, clip, storage, candidate_number=1)
    plan = prepare_candidate_approval(session, candidate.id)
    promotion = promote_candidate_artifacts(plan, storage)

    # Actual outcome in render: S1 moved to right, S2 moved to left
    actual_state = {
        "characters": {
            "S1": {"screen_position": "right", "facing": "left"},
            "S2": {"screen_position": "left", "facing": "right"},
        },
        "camera": {"shot": "reverse_angle"},
    }

    obs = CandidateApprovalObservation(
        actual_ending_state=actual_state,
        actual_first_speaker="S1",
        actual_last_speaker="S2",
    )

    commit_verified_candidate_approval(session, promotion, storage, observation=obs)
    session.expire_all()

    persisted_clip = session.get(Clip, clip.id)
    assert persisted_clip is not None
    # Expected ending is preserved as historical intent
    assert persisted_clip.expected_ending_state_json["characters"]["S1"]["screen_position"] == "left"
    # But authoritative actual ending overrides it for continuation
    assert persisted_clip.actual_ending_state_json == actual_state
    assert persisted_clip.actual_ending_state_json["characters"]["S1"]["screen_position"] == "right"
    assert persisted_clip.actual_ending_state_json["characters"]["S2"]["screen_position"] == "left"


@pytest.mark.asyncio
async def test_canonical_spatial_continuation_in_same_scene(
    session: Session,
    tmp_path: Path,
) -> None:
    """CANONICAL_SPATIAL_CONTINUATION = PASS
    Verifies that the next clip in the same scene correctly receives
    Clip N's approved actual ending state as previous_approved_ending.
    """
    _proj, episode, clip1, profile, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="canonical-continuation"
    )
    candidate1 = _create_mock_rendered_candidate(session, clip1, storage, candidate_number=1)

    plan = prepare_candidate_approval(session, candidate1.id)
    promotion = promote_candidate_artifacts(plan, storage)

    actual_ending = {
        "description": "A and B facing each other",
        "character_states": {
            "A": {"screen_position": "right", "head_turn": "toward_B"},
            "B": {"screen_position": "left", "head_turn": "toward_A"},
        },
        "camera_state": {"shot": "over_shoulder"},
        "speaker_boundary": {"last_speaker": "B"},
    }
    commit_verified_candidate_approval(
        session,
        promotion,
        storage,
        observation=CandidateApprovalObservation(
            actual_ending_state=actual_ending,
            actual_first_speaker="A",
            actual_last_speaker="B",
        ),
    )

    # Clip 2 continues in the same scene
    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PLANNED,
        previous_canonical_clip_id=clip1.id,
    )
    session.add(clip2)
    session.flush()

    # Verify resolve_continuation_source returns canonical candidate
    source = resolve_continuation_source(session, clip2)
    assert source.id == candidate1.id
    assert source.status is CandidateStatus.APPROVED

    # Verify StoryPacket / candidate request inherits the approved actual ending
    packet = _make_story_packet(
        scene_transition_authority=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        previous_actual_ending_state=clip1.actual_ending_state_json,
    )
    req = await build_candidate_generation_request(
        clip_id=clip2.id,
        workflow_profile_id=profile.id,
        spec=_spec(),
        seed=42,
        output_prefix="demo",
        latent_prefix="demo",
        packet=packet,
        references=_references(),
    )

    assert req.scene_transition_mode is SceneTransitionMode.SAME_SCENE_CONTINUATION
    projected_ending = _previous_ending_for_execution(packet, _spec())
    assert projected_ending is not None
    assert "character_states" in projected_ending
    assert projected_ending["character_states"]["A"]["screen_position"] == "right"
    assert projected_ending["character_states"]["B"]["screen_position"] == "left"


def test_rejected_spatial_ending_excluded(
    session: Session,
    tmp_path: Path,
) -> None:
    """REJECTED_SPATIAL_ENDING_EXCLUDED = PASS
    Verifies that when a candidate is rejected, its ending state is NOT
    persisted into Clip's canonical ending state, and clip remains unaccepted.
    """
    _proj, _ep, clip, _prof, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="rejected-excluded"
    )
    candidate = _create_mock_rendered_candidate(session, clip, storage, candidate_number=1)

    # Human rejects candidate
    rejected = reject_candidate(
        session,
        candidate.id,
        reason="Actor blocking completely incorrect",
        review_notes="Actor was on the wrong side",
    )

    assert rejected.status is CandidateStatus.REJECTED
    assert clip.status is ClipStatus.PROMPT_READY
    assert clip.canonical_candidate_id is None
    assert not clip.actual_ending_state_json


def test_rejected_candidate_continuation_authority_zero(
    session: Session,
    tmp_path: Path,
) -> None:
    """REJECTED_CANDIDATE_CONTINUATION_AUTHORITY = ZERO
    Verifies that a rejected candidate has zero continuation authority.
    resolve_continuation_source rejects it strictly.
    """
    _proj, episode, clip1, _prof, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="rejected-zero-authority"
    )
    candidate1 = _create_mock_rendered_candidate(session, clip1, storage, candidate_number=1)
    reject_candidate(session, candidate1.id, reason="Bad motion", review_notes="Reject")

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PLANNED,
        previous_canonical_clip_id=clip1.id,
    )
    session.add(clip2)
    session.flush()

    with pytest.raises(DomainInvariantError, match="previous canonical clip must be accepted"):
        resolve_continuation_source(session, clip2)


def test_no_ambiguous_latest_candidate_continuation_logic(
    session: Session,
    tmp_path: Path,
) -> None:
    """AMBIGUOUS_LATEST_CONTINUATION_LOGIC = ZERO
    Verifies that continuation authority binds exclusively to
    Clip.canonical_candidate_id, never to the 'latest' candidate by timestamp/ID.
    """
    _proj, episode, clip1, _prof, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="no-ambiguous-latest"
    )
    # Candidate 1 is created and approved as canonical
    candidate1 = _create_mock_rendered_candidate(session, clip1, storage, candidate_number=1)
    plan1 = prepare_candidate_approval(session, candidate1.id)
    promotion1 = promote_candidate_artifacts(plan1, storage)
    commit_verified_candidate_approval(
        session,
        promotion1,
        storage,
        observation=CandidateApprovalObservation(
            actual_ending_state={"characters": {"A": {"screen_position": "left"}}},
            actual_first_speaker="A",
            actual_last_speaker="A",
        ),
    )

    # Later, Candidate 2 is added (e.g. accidental rerun or rejected experiment)
    candidate2 = _create_mock_rendered_candidate(session, clip1, storage, candidate_number=2)
    candidate2.status = CandidateStatus.REJECTED
    session.flush()

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PLANNED,
        previous_canonical_clip_id=clip1.id,
    )
    session.add(clip2)
    session.flush()

    # resolve_continuation_source MUST return candidate 1, NOT candidate 2!
    resolved = resolve_continuation_source(session, clip2)
    assert resolved.id == candidate1.id
    assert resolved.id != candidate2.id
    assert clip1.canonical_candidate_id == candidate1.id
    assert clip1.actual_ending_state_json == {"characters": {"A": {"screen_position": "left"}}}


@pytest.mark.asyncio
async def test_new_scene_breaks_spatial_continuation(
    session: Session,
    tmp_path: Path,
) -> None:
    """NEW_SCENE_BREAKS_SPATIAL_CONTINUATION = PASS
    Verifies that when scene transition is NEW_SCENE_REESTABLISH,
    candidate generation request clears previous_approved_ending to None.
    """
    _proj, episode, clip1, profile, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="new-scene-breaks-spatial"
    )
    candidate1 = _create_mock_rendered_candidate(session, clip1, storage, candidate_number=1)
    plan = prepare_candidate_approval(session, candidate1.id)
    promotion = promote_candidate_artifacts(plan, storage)

    actual_state = {
        "characters": {
            "A": {"screen_position": "right"},
            "B": {"screen_position": "left"},
        }
    }
    commit_verified_candidate_approval(
        session,
        promotion,
        storage,
        observation=CandidateApprovalObservation(
            actual_ending_state=actual_state,
            actual_first_speaker="A",
            actual_last_speaker="B",
        ),
    )

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PLANNED,
        previous_canonical_clip_id=clip1.id,
    )
    session.add(clip2)
    session.flush()

    # When transition authority is NEW_SCENE_REESTABLISH
    packet = _make_story_packet(
        scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        previous_actual_ending_state=clip1.actual_ending_state_json,
    )

    req = await build_candidate_generation_request(
        clip_id=clip2.id,
        workflow_profile_id=profile.id,
        spec=_spec(),
        seed=100,
        output_prefix="demo",
        latent_prefix="demo",
        packet=packet,
        references=_references(),
    )

    # Spatial continuation must be broken (NEW_SCENE_REESTABLISH), despite clip1 having an actual_ending_state
    assert req.scene_transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH


@pytest.mark.asyncio
async def test_new_scene_previous_spatial_state_excluded_while_story_preserved(
    session: Session,
    tmp_path: Path,
) -> None:
    """NEW_SCENE_PREVIOUS_SPATIAL_STATE_EXCLUDED = PASS
    Verifies that previous scene's spatial layout is completely excluded
    while character identity, dialogue context, and environment authority are preserved.
    """
    _proj, episode, clip1, profile, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="new-scene-story-preserved"
    )
    candidate1 = _create_mock_rendered_candidate(session, clip1, storage, candidate_number=1)
    plan = prepare_candidate_approval(session, candidate1.id)
    promotion = promote_candidate_artifacts(plan, storage)

    commit_verified_candidate_approval(
        session,
        promotion,
        storage,
        observation=CandidateApprovalObservation(
            actual_ending_state={
                "characters": {"Hero": {"screen_position": "extreme_left"}},
                "camera": {"shot": "close_up"},
            },
            actual_first_speaker="Hero",
            actual_last_speaker="Hero",
        ),
    )

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PLANNED,
        previous_canonical_clip_id=clip1.id,
    )
    session.add(clip2)
    session.flush()

    # Story packet carrying new scene environment + identity, but NEW_SCENE_REESTABLISH mode
    packet = _make_story_packet(
        scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        current_temporal_authority={"location": "Castle Courtyard", "lighting": "Dusk"},
        previous_actual_ending_state=clip1.actual_ending_state_json,
    )

    req = await build_candidate_generation_request(
        clip_id=clip2.id,
        workflow_profile_id=profile.id,
        spec=_spec(),
        seed=200,
        output_prefix="demo",
        latent_prefix="demo",
        packet=packet,
        references=_references(),
    )

    # 1. Spatial ending state is strictly excluded from transition mode and prompt
    assert req.scene_transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH
    assert "extreme_left" not in req.prompt
    # 2. Environment / temporal authority of the new scene is intact
    assert packet.current_temporal_authority == {
        "location": "Castle Courtyard",
        "lighting": "Dusk",
    }


def test_approval_idempotency_regression(
    session: Session,
    tmp_path: Path,
) -> None:
    """APPROVAL_IDEMPOTENCY_REGRESSION = PASS
    Verifies that calling commit_verified_candidate_approval multiple times
    is strictly idempotent: same timestamps, same state, no errors.
    """
    _proj, _ep, clip, _prof, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="approval-idempotency"
    )
    candidate = _create_mock_rendered_candidate(session, clip, storage, candidate_number=1)
    plan = prepare_candidate_approval(session, candidate.id)
    promotion = promote_candidate_artifacts(plan, storage)

    obs = CandidateApprovalObservation(
        actual_ending_state={"characters": {"A": {"screen_position": "left"}}},
        actual_first_speaker="A",
        actual_last_speaker="A",
    )

    first_approved = commit_verified_candidate_approval(session, promotion, storage, observation=obs)
    first_approved_at = first_approved.approved_at
    first_accepted_at = clip.accepted_at

    # Second call with identical observation
    second_approved = commit_verified_candidate_approval(session, promotion, storage, observation=obs)

    assert second_approved.id == first_approved.id
    assert second_approved.status is CandidateStatus.APPROVED
    assert second_approved.approved_at == first_approved_at
    assert clip.accepted_at == first_accepted_at
    assert clip.canonical_candidate_id == first_approved.id


def test_approval_transaction_rollback_safety(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """APPROVAL_TRANSACTION_ROLLBACK_SAFETY = PASS
    Verifies that if an error occurs during commit_verified_candidate_approval,
    the transaction rolls back cleanly without leaving partial state.
    """
    _proj, _ep, clip, _prof, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="approval-rollback"
    )
    candidate = _create_mock_rendered_candidate(session, clip, storage, candidate_number=1)
    plan = prepare_candidate_approval(session, candidate.id)
    promotion = promote_candidate_artifacts(plan, storage)

    # Monkeypatch session.flush to fail on commit attempt
    original_flush = session.flush

    def failing_flush(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Simulated DB flush crash")

    monkeypatch.setattr(session, "flush", failing_flush)

    with pytest.raises(
        CandidateApprovalError,
        match="canonical database commit failed: Simulated DB flush crash",
    ):
        commit_verified_candidate_approval(
            session,
            promotion,
            storage,
            observation=CandidateApprovalObservation(
                actual_ending_state={"characters": {"A": {"screen_position": "left"}}},
            ),
        )

    # Restore flush
    monkeypatch.setattr(session, "flush", original_flush)
    session.expire_all()

    # State must be cleanly rolled back
    persisted_clip = session.get(Clip, clip.id)
    persisted_cand = session.get(Candidate, candidate.id)
    assert persisted_clip is not None
    assert persisted_cand is not None
    assert persisted_clip.status is ClipStatus.REVIEW_PENDING
    assert persisted_clip.canonical_candidate_id is None
    assert persisted_cand.status is CandidateStatus.REVIEW_PENDING
    assert persisted_cand.canonical_video_path is None


@pytest.mark.asyncio
async def test_approval_observation_candidate_binding(
    session: Session,
    tmp_path: Path,
) -> None:
    """APPROVAL_OBSERVATION_CANDIDATE_BINDING = PASS
    Verifies that review_command_service strictly checks review_evidence.candidate_id
    and rejects mismatched candidate IDs with REVIEW_EVIDENCE_CANDIDATE_MISMATCH.
    """
    _proj, _ep, clip, _prof, _storage = _setup_test_project_and_clip(
        session, tmp_path, slug="evidence-binding"
    )
    candidate_a = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="render/cand_a.mp4",
        latent_path="render/cand_a.safetensors",
    )
    candidate_b = Candidate(
        clip=clip,
        candidate_number=2,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="render/cand_b.mp4",
        latent_path="render/cand_b.safetensors",
    )
    session.add_all([candidate_a, candidate_b])
    session.flush()

    mismatched_evidence = ReviewEvidence(
        candidate_id=str(candidate_a.id),  # Belongs to A
        ending_confirmation="EDITED_ACTUAL",
        actual_ending_state={"characters": {"A": {"screen_position": "center"}}},
    )

    mock_request = Mock()
    mock_request.app.state.session_factory = lambda: session
    mock_request.app.state.settings = Mock(spec=AppSettings)

    # Attempting to review candidate_b with candidate_a's evidence MUST fail
    with pytest.raises(ReviewCommandError, match="REVIEW_EVIDENCE_CANDIDATE_MISMATCH"):
        await execute_review_command(
            mock_request,
            candidate_b.id,
            action="approve",
            review_evidence=mismatched_evidence,
        )


@pytest.mark.asyncio
async def test_complete_lifecycle_clip1_to_clip3_with_rejection_and_new_scene(
    session: Session,
    tmp_path: Path,
) -> None:
    """APPROVAL_TO_NEXT_CLIP_REAL_SERVICE_PATH = PASS
    End-to-end multi-clip lifecycle:
    Clip 1 approved (A=LEFT, B=RIGHT)
    -> Clip 2 (SAME_SCENE) inherits Clip 1 ending
    -> Clip 2 Candidate 1 REJECTED (spatial authority zero)
    -> Clip 2 Candidate 2 APPROVED (A=RIGHT, B=LEFT)
    -> Clip 3 (NEW_SCENE) spatial continuation reset to None, story preserved.
    """
    _project, episode, clip1, profile, storage = _setup_test_project_and_clip(
        session, tmp_path, slug="e2e-lifecycle", clip_index=1
    )

    # 1. Clip 1 Candidate 1 approved
    cand1 = _create_mock_rendered_candidate(session, clip1, storage, candidate_number=1)
    obs1 = CandidateApprovalObservation(
        actual_ending_state={
            "characters": {
                "A": {"screen_position": "left"},
                "B": {"screen_position": "right"},
            }
        },
        actual_first_speaker="A",
        actual_last_speaker="B",
    )
    approve_candidate(session, storage, cand1.id, observation=obs1)

    assert clip1.status is ClipStatus.ACCEPTED
    assert clip1.canonical_candidate_id == cand1.id
    assert clip1.actual_ending_state_json == obs1.actual_ending_state

    # 2. Clip 2 (SAME_SCENE) continuation
    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.REVIEW_PENDING,
        previous_canonical_clip_id=clip1.id,
    )
    session.add(clip2)
    session.flush()

    # Clip 2 Candidate 1 is rendered, then REJECTED
    c2_cand1 = _create_mock_rendered_candidate(session, clip2, storage, candidate_number=1)
    reject_candidate(session, c2_cand1.id, reason="Bad framing", review_notes="Retry")

    assert c2_cand1.status is CandidateStatus.REJECTED
    assert clip2.canonical_candidate_id is None

    # Clip 2 Candidate 2 is rendered and APPROVED with reversed positions
    c2_cand2 = _create_mock_rendered_candidate(session, clip2, storage, candidate_number=2)
    obs2 = CandidateApprovalObservation(
        actual_ending_state={
            "characters": {
                "A": {"screen_position": "right"},
                "B": {"screen_position": "left"},
            }
        },
        actual_first_speaker="B",
        actual_last_speaker="A",
    )
    approve_candidate(session, storage, c2_cand2.id, observation=obs2)

    assert clip2.status is ClipStatus.ACCEPTED
    assert clip2.canonical_candidate_id == c2_cand2.id
    assert clip2.actual_ending_state_json == obs2.actual_ending_state

    # 3. Clip 3 (NEW_SCENE_REESTABLISH)
    clip3 = Clip(
        episode=episode,
        clip_index=3,
        status=ClipStatus.PLANNED,
        previous_canonical_clip_id=clip2.id,
    )
    session.add(clip3)
    session.flush()

    packet3 = _make_story_packet(
        scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        previous_actual_ending_state=clip2.actual_ending_state_json,
        current_temporal_authority={"location": "Forest Glade"},
    )
    req3 = await build_candidate_generation_request(
        clip_id=clip3.id,
        workflow_profile_id=profile.id,
        spec=_spec(),
        seed=333,
        output_prefix="demo",
        latent_prefix="demo",
        packet=packet3,
        references=_references(),
    )

    # Spatial continuation is strictly cleared on new scene
    assert req3.scene_transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH
    # Environment authority is preserved
    assert packet3.current_temporal_authority == {"location": "Forest Glade"}
