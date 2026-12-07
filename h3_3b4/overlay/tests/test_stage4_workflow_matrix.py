"""Stage 4 -- Workflow / Profile Matrix + Real Production Entry Validation.

Tests cover:
1. Role resolution matrix (Clip 1, SAME_SCENE_CONTINUATION, SAME_SCENE_NEW_SHOT, NEW_SCENE_REESTABLISH).
2. Defense-in-depth against invalid/corrupted transition enums and illegal transitions.
3. Invariant: NEW_SCENE_REESTABLISH preserves clip index, excludes previous latent load, saves current clip latent.
4. Incompatible profile overrides fail closed (all 6 combinations).
5. Missing scene transition authority on later clips fails closed (SCENE_TRANSITION_AUTHORITY_MISSING).
6. SPEAKER_FIX role is retry-specific, never auto-selected on normal speaker handoff.
7. Profile override cannot rewrite story transition authority.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from _valid_contract_fixture import (
    mock_workflow_injector as _mock_injector,
)
from _valid_contract_fixture import (
    valid_contract_kwargs as _valid_contract_kwargs,
)
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    RetryAction,
    SceneTransitionMode,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.quality_gate import ClipQualityGateError
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    CandidateGenerationRequest,
    prepare_candidate_generation,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.workflow_selection import (
    WorkflowSelectionError,
    resolve_candidate_workflow,
    role_for_candidate,
)
from h3_studio.workflows.injector import ReferenceInjection
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles


def _project_and_episode(
    session: Session,
    *,
    slug: str = "wf-matrix",
) -> tuple[Project, Episode]:
    project = Project(
        name="Workflow Matrix",
        slug=slug,
        settings_json={"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"},
    )
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=660)
    session.add(project)
    session.flush()
    return project, episode


def _profile(
    project: Project,
    *,
    key: str,
    mode: WorkflowMode,
) -> WorkflowProfile:
    return WorkflowProfile(
        project=project,
        key=key,
        display_name=key,
        backend_key="comfyui.minimax_h3",
        mode=mode,
        version=1,
        capabilities_json={
            "supports_start": mode is WorkflowMode.START,
            "supports_continue": mode is WorkflowMode.CONTINUE,
            "supports_motion_context": mode is WorkflowMode.CONTINUE,
        },
    )


def _reference() -> ReferenceInjection:
    return ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE,
        slot_index=1,
        input_path="project/subject_v1.png",
    )


def _mock_injector_with_latent(
    *,
    workflow_mode: str,
    video_context: int | None = None,
    audio_context: int | None = None,
):
    from h3_studio.workflows.injector import InjectedWorkflow
    injector = _mock_injector(
        workflow_mode=workflow_mode,
        video_context=video_context,
        audio_context=audio_context,
    )
    orig_build = injector.build.side_effect

    def _custom_build(request: object) -> InjectedWorkflow:
        wf = orig_build(request)
        latent_prefix = getattr(request, "latent_prefix", "latent")
        prompt = dict(wf.prompt)
        prompt["167"] = {
            "class_type": "SaveLatent",
            "inputs": {"filename_prefix": f"{latent_prefix}/latent"},
        }
        return InjectedWorkflow(prompt=prompt, metadata=wf.metadata)

    injector.build.side_effect = _custom_build
    return injector


# ==============================================================================
# 1. ROLE RESOLUTION MATRIX TESTS
# ==============================================================================


def test_clip1_always_resolves_to_start_role() -> None:
    role = role_for_candidate(clip_index=1)
    assert role is WorkflowRole.START

    role_with_reestablish = role_for_candidate(
        clip_index=1, scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH
    )
    assert role_with_reestablish is WorkflowRole.START


def test_clip1_rejects_continuation_transition_modes() -> None:
    with pytest.raises(WorkflowSelectionError, match="Clip 1 cannot have a continuation"):
        role_for_candidate(
            clip_index=1, scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION
        )

    with pytest.raises(WorkflowSelectionError, match="Clip 1 cannot have a continuation"):
        role_for_candidate(
            clip_index=1, scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT
        )


def test_clip1_rejects_speaker_fix_retry_action() -> None:
    with pytest.raises(WorkflowSelectionError, match="Speaker Fix requires a continuation"):
        role_for_candidate(clip_index=1, retry_action=RetryAction.SPEAKER_FIX_5CTX)


def test_later_clip_same_scene_continuation_resolves_to_continue_role() -> None:
    role = role_for_candidate(
        clip_index=2, scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION
    )
    assert role is WorkflowRole.CONTINUE

    role_clip10 = role_for_candidate(
        clip_index=10, scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION
    )
    assert role_clip10 is WorkflowRole.CONTINUE


def test_later_clip_same_scene_new_shot_resolves_to_continue_role() -> None:
    role = role_for_candidate(
        clip_index=3, scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT
    )
    assert role is WorkflowRole.CONTINUE


def test_later_clip_new_scene_reestablish_resolves_to_start_role() -> None:
    role = role_for_candidate(
        clip_index=42, scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH
    )
    assert role is WorkflowRole.START


def test_normal_speaker_change_does_not_select_speaker_fix() -> None:
    # Normal continuation across clips with changing speakers (retry_action=None)
    role = role_for_candidate(
        clip_index=2,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        retry_action=None,
    )
    assert role is WorkflowRole.CONTINUE
    assert role is not WorkflowRole.SPEAKER_FIX


def test_speaker_fix_selected_only_on_retry_action_speaker_fix_5ctx() -> None:
    role = role_for_candidate(
        clip_index=2,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        retry_action=RetryAction.SPEAKER_FIX_5CTX,
    )
    assert role is WorkflowRole.SPEAKER_FIX


def test_new_scene_reestablish_rejects_speaker_fix_retry() -> None:
    with pytest.raises(WorkflowSelectionError, match="Speaker Fix is incompatible with NEW_SCENE_REESTABLISH"):
        role_for_candidate(
            clip_index=5,
            scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
        )


def test_role_for_candidate_defense_in_depth_invalid_transition() -> None:
    with pytest.raises(WorkflowSelectionError, match="invalid scene transition mode"):
        role_for_candidate(clip_index=2, scene_transition_mode="CORRUPTED_VALUE")  # type: ignore[arg-type]

    with pytest.raises(WorkflowSelectionError, match="invalid scene transition mode"):
        role_for_candidate(clip_index=2, scene_transition_mode=12345)  # type: ignore[arg-type]


def test_resolve_candidate_workflow_matrix(session: Session) -> None:
    project, episode = _project_and_episode(session, slug="matrix-res")
    profiles = ensure_builtin_workflow_profiles(session, project)

    # Clip 1 -> START profile
    c1 = resolve_candidate_workflow(project, episode, clip_index=1, profiles=profiles)
    assert c1.role is WorkflowRole.START
    assert c1.profile.key == "h3_start_voicelock"

    # Clip 2 + SAME_SCENE_CONTINUATION -> CONTINUE profile (22/22)
    c2 = resolve_candidate_workflow(
        project, episode, clip_index=2, profiles=profiles,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
    )
    assert c2.role is WorkflowRole.CONTINUE
    assert c2.profile.key == "h3_continue_voicelock_22_22"

    # Clip 3 + SAME_SCENE_NEW_SHOT -> CONTINUE profile (22/22)
    c3 = resolve_candidate_workflow(
        project, episode, clip_index=3, profiles=profiles,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT,
    )
    assert c3.role is WorkflowRole.CONTINUE
    assert c3.profile.key == "h3_continue_voicelock_22_22"

    # Clip 4 + NEW_SCENE_REESTABLISH -> START profile
    c4 = resolve_candidate_workflow(
        project, episode, clip_index=4, profiles=profiles,
        scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )
    assert c4.role is WorkflowRole.START
    assert c4.profile.key == "h3_start_voicelock"


# ==============================================================================
# 2. CANDIDATE GENERATION PREPARATION INVARIANTS
# ==============================================================================


def test_clip1_start_workflow_no_latent_load_saves_clip1(session: Session) -> None:
    project, episode = _project_and_episode(session, slug="clip1-start")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    session.add_all([clip, profile])
    session.flush()

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = prepare_candidate_generation(
        session,
        injector,
        CandidateGenerationRequest(
            clip_id=clip.id,
            workflow_profile_id=profile.id,
            seed=42,
            output_prefix="projects/demo/video/clip_001/candidate_001",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
            **_valid_contract_kwargs(),
        ),
    )

    build_request = injector.build.call_args.args[0]
    assert build_request.clip_index == 1
    assert build_request.previous_canonical_latent is None
    continuity = prepared.candidate.workflow_snapshot_json["metadata"]["continuity_contract"]
    assert continuity["load_latent_path"] is None
    assert "clip_001/candidate_001/latent" in continuity["save_latent_target"]


def test_later_clip_same_scene_continuation_loads_latent_and_saves_current(
    session: Session, tmp_path: Path,
) -> None:
    canonical_latent = tmp_path / "clip_00001.safetensors"
    canonical_latent.touch()

    project, episode = _project_and_episode(session, slug="c2-cont")
    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
    approved = Candidate(
        clip=clip1, candidate_number=1, status=CandidateStatus.APPROVED,
        latent_path=str(canonical_latent), canonical_latent_path=str(canonical_latent),
    )
    clip1.canonical_candidate = approved
    clip2 = Clip(
        episode=episode, clip_index=2, status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip1,
    )
    profile = _profile(project, key="h3_continue_voicelock_22_22", mode=WorkflowMode.CONTINUE)
    session.add_all([clip1, approved, clip2, profile])
    session.flush()

    injector = _mock_injector_with_latent(workflow_mode="CONTINUE", video_context=22, audio_context=22)
    prepared = prepare_candidate_generation(
        session,
        injector,
        CandidateGenerationRequest(
            clip_id=clip2.id,
            workflow_profile_id=profile.id,
            seed=55,
            output_prefix="projects/demo/video/clip_002/candidate_001",
            latent_prefix="projects/demo/latent/clip_002",
            references=(_reference(),),
            scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
            **_valid_contract_kwargs(
                workflow_role="CONTINUE",
                previous_ending={
                    "description": "The harbor is calm, evening light fading.",
                    "environment_state": {"lighting": "fading evening light"},
                    "evidence": {"rendered_video_sha256": "v" * 64, "final_frame_sha256": "f" * 64},
                },
            ),
        ),
    )

    build_request = injector.build.call_args.args[0]
    assert build_request.previous_clip_index == 1
    assert build_request.previous_canonical_latent == canonical_latent
    continuity = prepared.candidate.workflow_snapshot_json["metadata"]["continuity_contract"]
    assert continuity["load_latent_path"] == str(canonical_latent)
    assert "clip_002/candidate_001/latent" in continuity["save_latent_target"]


def test_later_clip_same_scene_new_shot_loads_latent_and_saves_current(
    session: Session, tmp_path: Path,
) -> None:
    canonical_latent = tmp_path / "clip_00002.safetensors"
    canonical_latent.touch()

    project, episode = _project_and_episode(session, slug="c3-new-shot")
    clip2 = Clip(episode=episode, clip_index=2, status=ClipStatus.ACCEPTED)
    approved = Candidate(
        clip=clip2, candidate_number=1, status=CandidateStatus.APPROVED,
        latent_path=str(canonical_latent), canonical_latent_path=str(canonical_latent),
    )
    clip2.canonical_candidate = approved
    clip3 = Clip(
        episode=episode, clip_index=3, status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip2,
    )
    profile = _profile(project, key="h3_continue_voicelock_22_22", mode=WorkflowMode.CONTINUE)
    session.add_all([clip2, approved, clip3, profile])
    session.flush()

    injector = _mock_injector_with_latent(workflow_mode="CONTINUE", video_context=22, audio_context=22)
    prepared = prepare_candidate_generation(
        session,
        injector,
        CandidateGenerationRequest(
            clip_id=clip3.id,
            workflow_profile_id=profile.id,
            seed=77,
            output_prefix="projects/demo/video/clip_003/candidate_001",
            latent_prefix="projects/demo/latent/clip_003",
            references=(_reference(),),
            scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT,
            **_valid_contract_kwargs(
                workflow_role="CONTINUE",
                previous_ending={
                    "description": "The harbor is calm, evening light fading.",
                    "environment_state": {"lighting": "fading evening light"},
                    "evidence": {"rendered_video_sha256": "v" * 64, "final_frame_sha256": "f" * 64},
                },
            ),
        ),
    )

    build_request = injector.build.call_args.args[0]
    assert build_request.previous_clip_index == 2
    assert build_request.previous_canonical_latent == canonical_latent
    continuity = prepared.candidate.workflow_snapshot_json["metadata"]["continuity_contract"]
    assert continuity["load_latent_path"] == str(canonical_latent)
    assert "clip_003/candidate_001/latent" in continuity["save_latent_target"]


def test_later_clip_new_scene_reestablish_preserves_clip_index_excludes_previous_latent_saves_current(
    session: Session, tmp_path: Path,
) -> None:
    canonical_latent = tmp_path / "clip_00041.safetensors"
    canonical_latent.touch()

    project, episode = _project_and_episode(session, slug="c42-reestablish")
    clip41 = Clip(episode=episode, clip_index=41, status=ClipStatus.ACCEPTED)
    approved41 = Candidate(
        clip=clip41, candidate_number=1, status=CandidateStatus.APPROVED,
        latent_path=str(canonical_latent), canonical_latent_path=str(canonical_latent),
    )
    clip41.canonical_candidate = approved41
    clip42 = Clip(
        episode=episode, clip_index=42, status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip41,
    )
    profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    session.add_all([clip41, approved41, clip42, profile])
    session.flush()

    injector = _mock_injector_with_latent(workflow_mode="START")
    prepared = prepare_candidate_generation(
        session,
        injector,
        CandidateGenerationRequest(
            clip_id=clip42.id,
            workflow_profile_id=profile.id,
            seed=999,
            output_prefix="projects/demo/video/clip_042/candidate_001",
            latent_prefix="projects/demo/latent/clip_042",
            references=(_reference(),),
            scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
            **_valid_contract_kwargs(workflow_role="START"),
        ),
    )

    # Invariants verification:
    # 1. NEW_SCENE_START_PRESERVES_CURRENT_CLIP_INDEX: clip index remains 42
    assert clip42.clip_index == 42
    build_request = injector.build.call_args.args[0]
    assert build_request.clip_index == 42

    # 2. NEW_SCENE_PREVIOUS_LATENT_EXCLUDED: previous latent is NOT loaded
    assert build_request.previous_canonical_latent is None
    continuity = prepared.candidate.workflow_snapshot_json["metadata"]["continuity_contract"]
    assert continuity["load_latent_path"] is None

    # 3. NEW_SCENE_START_SAVE_TARGET_CURRENT_CLIP: save latent target is current clip 42
    assert "clip_042/candidate_001/latent" in continuity["save_latent_target"]


# ==============================================================================
# 3. INCOMPATIBLE PROFILE OVERRIDES (ALL 6 FAIL CLOSED)
# ==============================================================================


def test_incompatible_override_new_scene_reestablish_with_continue_profile_fails(
    session: Session,
) -> None:
    project, episode = _project_and_episode(session, slug="incomp-1")
    clip = Clip(episode=episode, clip_index=42, status=ClipStatus.PROMPT_READY)
    continue_profile = _profile(project, key="h3_continue_voicelock_22_22", mode=WorkflowMode.CONTINUE)
    session.add_all([clip, continue_profile])
    session.flush()

    with pytest.raises(CandidateGenerationError, match="clip 42 requires START workflow"):
        prepare_candidate_generation(
            session,
            _mock_injector(workflow_mode="CONTINUE"),
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=continue_profile.id,
                seed=1,
                output_prefix="video",
                latent_prefix="latent",
                references=(_reference(),),
                scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
                **_valid_contract_kwargs(),
            ),
        )


def test_incompatible_override_new_scene_reestablish_with_speaker_fix_fails(
    session: Session,
) -> None:
    project, episode = _project_and_episode(session, slug="incomp-2")
    clip = Clip(episode=episode, clip_index=42, status=ClipStatus.PROMPT_READY)
    start_profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    session.add_all([clip, start_profile])
    session.flush()

    with pytest.raises(CandidateGenerationError, match="Speaker Fix is incompatible with NEW_SCENE_REESTABLISH"):
        prepare_candidate_generation(
            session,
            _mock_injector(workflow_mode="START"),
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=start_profile.id,
                seed=1,
                output_prefix="video",
                latent_prefix="latent",
                references=(_reference(),),
                scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
                retry_action=RetryAction.SPEAKER_FIX_5CTX,
                **_valid_contract_kwargs(),
            ),
        )


def test_incompatible_override_same_scene_continuation_with_start_profile_fails(
    session: Session,
) -> None:
    project, episode = _project_and_episode(session, slug="incomp-3")
    clip = Clip(episode=episode, clip_index=2, status=ClipStatus.PROMPT_READY)
    start_profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    session.add_all([clip, start_profile])
    session.flush()

    with pytest.raises(CandidateGenerationError, match="clip 2 requires CONTINUE workflow"):
        prepare_candidate_generation(
            session,
            _mock_injector(workflow_mode="START"),
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=start_profile.id,
                seed=1,
                output_prefix="video",
                latent_prefix="latent",
                references=(_reference(),),
                scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
                **_valid_contract_kwargs(),
            ),
        )


def test_incompatible_override_same_scene_new_shot_with_start_profile_fails(
    session: Session,
) -> None:
    project, episode = _project_and_episode(session, slug="incomp-4")
    clip = Clip(episode=episode, clip_index=3, status=ClipStatus.PROMPT_READY)
    start_profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    session.add_all([clip, start_profile])
    session.flush()

    with pytest.raises(CandidateGenerationError, match="clip 3 requires CONTINUE workflow"):
        prepare_candidate_generation(
            session,
            _mock_injector(workflow_mode="START"),
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=start_profile.id,
                seed=1,
                output_prefix="video",
                latent_prefix="latent",
                references=(_reference(),),
                scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT,
                **_valid_contract_kwargs(),
            ),
        )


def test_incompatible_override_clip1_with_continue_profile_fails(
    session: Session,
) -> None:
    project, episode = _project_and_episode(session, slug="incomp-5")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    continue_profile = _profile(project, key="h3_continue_voicelock_22_22", mode=WorkflowMode.CONTINUE)
    session.add_all([clip, continue_profile])
    session.flush()

    with pytest.raises(CandidateGenerationError, match="clip 1 requires START workflow"):
        prepare_candidate_generation(
            session,
            _mock_injector(workflow_mode="CONTINUE"),
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=continue_profile.id,
                seed=1,
                output_prefix="video",
                latent_prefix="latent",
                references=(_reference(),),
                **_valid_contract_kwargs(),
            ),
        )


def test_incompatible_override_clip1_with_speaker_fix_fails(
    session: Session,
) -> None:
    project, episode = _project_and_episode(session, slug="incomp-6")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    start_profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    session.add_all([clip, start_profile])
    session.flush()

    with pytest.raises(CandidateGenerationError, match="Speaker Fix requires a continuation clip"):
        prepare_candidate_generation(
            session,
            _mock_injector(workflow_mode="START"),
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=start_profile.id,
                seed=1,
                output_prefix="video",
                latent_prefix="latent",
                references=(_reference(),),
                retry_action=RetryAction.SPEAKER_FIX_5CTX,
                **_valid_contract_kwargs(),
            ),
        )


# ==============================================================================
# 4. MISSING TRANSITION AUTHORITY AND DEFENSE-IN-DEPTH
# ==============================================================================


def test_missing_scene_transition_authority_on_later_clip_fails_closed(
    session: Session,
) -> None:
    project, episode = _project_and_episode(session, slug="missing-trans")
    clip = Clip(episode=episode, clip_index=2, status=ClipStatus.PROMPT_READY)
    continue_profile = _profile(project, key="h3_continue_voicelock_22_22", mode=WorkflowMode.CONTINUE)
    session.add_all([clip, continue_profile])
    session.flush()

    kwargs = _valid_contract_kwargs(workflow_role="CONTINUE")
    kwargs["quality_gate_json"]["prompt_profile"] = "h3-timeline-first-hybrid-ref2va-v3"

    with pytest.raises(CandidateGenerationError, match="SCENE_TRANSITION_AUTHORITY_MISSING"):
        prepare_candidate_generation(
            session,
            _mock_injector(workflow_mode="CONTINUE"),
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=continue_profile.id,
                seed=1,
                output_prefix="video",
                latent_prefix="latent",
                references=(_reference(),),
                scene_transition_mode=None,  # Missing!
                **kwargs,
            ),
        )


def test_invalid_transition_mode_fails_closed_in_prepare_candidate_generation(
    session: Session,
) -> None:
    project, episode = _project_and_episode(session, slug="invalid-trans")
    clip = Clip(episode=episode, clip_index=2, status=ClipStatus.PROMPT_READY)
    continue_profile = _profile(project, key="h3_continue_voicelock_22_22", mode=WorkflowMode.CONTINUE)
    session.add_all([clip, continue_profile])
    session.flush()

    with pytest.raises(CandidateGenerationError, match="invalid scene transition mode"):
        prepare_candidate_generation(
            session,
            _mock_injector(workflow_mode="CONTINUE"),
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=continue_profile.id,
                seed=1,
                output_prefix="video",
                latent_prefix="latent",
                references=(_reference(),),
                scene_transition_mode="NOT_A_VALID_MODE",  # type: ignore[arg-type]
                **_valid_contract_kwargs(workflow_role="CONTINUE"),
            ),
        )


# ==============================================================================
# 5. STORYPACKET TRANSITION AUTHORITY & ADAPTER PRECEDENCE
# ==============================================================================


def _spec_for_adapter() -> ClipSpec:
    return ClipSpec(
        purpose="advance",
        story_intent="They arrive.",
        style="stylized",
        continuity="continue",
        camera="medium",
        actions="walk",
        audio="dialogue",
        ending_state="settled",
        bindings=(
            SpeakerBinding(
                speaker_key="S-A",
                subject_index=1,
                character_label="Nova",
                picture_slot_indexes=(1,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="S-A", text="Here."),),
        first_speaker="S-A",
        last_speaker="S-A",
    )


def _references_for_adapter() -> tuple[ReferenceInjection, ...]:
    return (
        ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="nova.png"),
        ReferenceInjection(slot_kind=ReferenceSlotKind.AUDIO, slot_index=2, input_path="voice.wav"),
    )


@pytest.mark.asyncio
async def test_candidate_adapter_derives_transition_authority_from_packet() -> None:
    packet = StoryPacket(
        episode_title="Ep", act_title="Act", scene_title="Scene", beat_title="Beat",
        goal="goal", conflict="conflict", required_change="change", valid_speakers=("S-A",),
        scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )

    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=_spec_for_adapter(),
        seed=101,
        output_prefix="video",
        latent_prefix="latent",
        references=_references_for_adapter(),
        packet=packet,
    )

    assert request.scene_transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH


@pytest.mark.asyncio
async def test_candidate_adapter_rejects_conflicting_transition_param() -> None:
    packet = StoryPacket(
        episode_title="Ep", act_title="Act", scene_title="Scene", beat_title="Beat",
        goal="goal", conflict="conflict", required_change="change", valid_speakers=("S-A",),
        scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )

    with pytest.raises(ClipQualityGateError, match="SCENE_TRANSITION_AUTHORITY_CONFLICT"):
        await build_candidate_generation_request(
            clip_id=uuid.uuid4(),
            workflow_profile_id=uuid.uuid4(),
            spec=_spec_for_adapter(),
            seed=101,
            output_prefix="video",
            latent_prefix="latent",
            references=_references_for_adapter(),
            packet=packet,
            scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,  # Conflicts!
        )


@pytest.mark.asyncio
async def test_candidate_adapter_rejects_conflicting_manual_override() -> None:
    packet = StoryPacket(
        episode_title="Ep", act_title="Act", scene_title="Scene", beat_title="Beat",
        goal="goal", conflict="conflict", required_change="change", valid_speakers=("S-A",),
        scene_transition_authority=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )

    with pytest.raises(ClipQualityGateError, match="SCENE_TRANSITION_AUTHORITY_CONFLICT"):
        await build_candidate_generation_request(
            clip_id=uuid.uuid4(),
            workflow_profile_id=uuid.uuid4(),
            spec=_spec_for_adapter(),
            seed=101,
            output_prefix="video",
            latent_prefix="latent",
            references=_references_for_adapter(),
            packet=packet,
            manual_override_json={"scene_transition_mode": "SAME_SCENE_CONTINUATION"},
        )
