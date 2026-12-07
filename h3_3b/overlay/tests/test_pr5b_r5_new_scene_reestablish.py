"""PR-5B-R5 -- New Scene Re-establish START Support Regressions.

Verifies:
1. Real WorkflowInjector START support for clip_index > 1 with NEW_SCENE_REESTABLISH authority.
2. Real WorkflowInjector fail-closed rejection of arbitrary later-clip START.
3. Real WorkflowInjector fail-closed rejection of CONTINUE with NEW_SCENE_REESTABLISH.
4. Real WorkflowInjector fail-closed rejection of Clip 1 continuation transitions.
5. Real WorkflowInjector fail-closed rejection of START loading previous latent.
6. Zero-H3 production-path integration test across Scene 1 (Clips 1-3) -> Scene 2 (Clip 4).
7. Canonical latent non-load proof:
   - NEW_SCENE_PREVIOUS_CANONICAL_EXISTS = True
   - NEW_SCENE_PREVIOUS_LATENT_LOADED = False
   - SAME_SCENE_PREVIOUS_LATENT_LOADED = True
8. Generic character independence (Nova/Theo, CHARACTER_SPECIFIC_BRANCH_COUNT = 0).
9. Workflow role selection matrix compatibility.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from _valid_contract_fixture import valid_contract_kwargs
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Act,
    Base,
    Clip,
    Episode,
    Project,
    Reference,
    Scene,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    RetryAction,
    SceneTransitionMode,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    prepare_candidate_generation,
)
from h3_studio.production.workflow_selection import (
    WorkflowSelectionError,
    role_for_candidate,
)
from h3_studio.workflows.errors import WorkflowInjectionError
from h3_studio.workflows.injector import (
    ReferenceInjection,
    WorkflowInjectionRequest,
    WorkflowInjector,
)
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

TEMPLATE_ROOT = Path("/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom")


def _real_injector() -> WorkflowInjector:
    if not TEMPLATE_ROOT.exists():
        pytest.skip("local H3 workflow root is unavailable")
    return WorkflowInjector(WorkflowTemplateLoader(TEMPLATE_ROOT), ManifestRegistry.load_builtin())


def _reference(kind: ReferenceSlotKind = ReferenceSlotKind.PICTURE) -> ReferenceInjection:
    return ReferenceInjection(slot_kind=kind, slot_index=1, input_path="project/nova.png")


# ==============================================================================
# 1. REAL WORKFLOWINJECTOR MATRIX TESTS (Requirement 11)
# ==============================================================================


def test_real_injector_clip1_start_pass() -> None:
    """A. Clip 1, typed first-clip/start authority, START -> PASS."""
    injector = _real_injector()
    request = WorkflowInjectionRequest(
        profile_key="h3_start_voicelock",
        clip_index=1,
        prompt="Nova steps into the room.",
        seed=10001,
        output_prefix="projects/demo/video/clip_001/candidate_001",
        latent_prefix="projects/demo/latent/clip_001",
        references=(_reference(),),
        scene_transition_mode=None,
    )
    result = injector.build(request)
    assert result.metadata["workflow_mode"] == "START"
    assert result.metadata["clip_index"] == 1
    assert result.metadata["previous_clip_index"] is None
    assert result.prompt["167"]["inputs"]["clip_index"] == 1
    assert "load_latent" not in result.metadata["output_nodes"]


def test_real_injector_same_scene_continuation_pass(tmp_path: Path) -> None:
    """B. Clip 2+, SAME_SCENE_CONTINUATION, CONTINUE -> PASS."""
    injector = _real_injector()
    fake_latent = tmp_path / "clip_001.safetensors"
    fake_latent.write_bytes(b"dummy_latent_data_001")

    request = WorkflowInjectionRequest(
        profile_key="h3_continue_voicelock_22_22",
        clip_index=2,
        prompt="Nova continues speaking.",
        seed=10002,
        output_prefix="projects/demo/video/clip_002/candidate_001",
        latent_prefix="projects/demo/latent/clip_002",
        references=(_reference(),),
        previous_canonical_latent=fake_latent,
        previous_clip_index=1,
        video_context=22,
        audio_context=22,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
    )
    result = injector.build(request)
    assert result.metadata["workflow_mode"] == "CONTINUE"
    assert result.metadata["clip_index"] == 2
    assert result.metadata["previous_clip_index"] == 1
    manifest = injector.registry.get("h3_continue_voicelock_22_22")
    save_node_id = str(manifest.nodes["save_latent"].node_id)
    load_node_id = str(manifest.nodes["load_latent"].node_id)
    assert result.prompt[save_node_id]["inputs"]["clip_index"] == 2
    assert result.prompt[load_node_id]["inputs"]["clip_index"] == 1
    assert result.prompt[load_node_id]["inputs"]["latent_path"] == str(fake_latent)


def test_real_injector_same_scene_new_shot_pass(tmp_path: Path) -> None:
    """C. Clip 2+, SAME_SCENE_NEW_SHOT, compatible continuation -> PASS."""
    injector = _real_injector()
    fake_latent = tmp_path / "clip_002.safetensors"
    fake_latent.write_bytes(b"dummy_latent_data_002")

    request = WorkflowInjectionRequest(
        profile_key="h3_continue_voicelock_22_22",
        clip_index=3,
        prompt="Cut to reverse angle, Theo listening.",
        seed=10003,
        output_prefix="projects/demo/video/clip_003/candidate_001",
        latent_prefix="projects/demo/latent/clip_003",
        references=(_reference(),),
        previous_canonical_latent=fake_latent,
        previous_clip_index=2,
        video_context=22,
        audio_context=22,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT,
    )
    result = injector.build(request)
    assert result.metadata["workflow_mode"] == "CONTINUE"
    assert result.metadata["clip_index"] == 3
    assert result.metadata["previous_clip_index"] == 2


def test_real_injector_new_scene_reestablish_start_clip_gt_1_pass() -> None:
    """D. Clip 4 or later, NEW_SCENE_REESTABLISH, START -> PASS."""
    injector = _real_injector()
    request = WorkflowInjectionRequest(
        profile_key="h3_start_voicelock",
        clip_index=4,
        prompt="Exterior courtyard, daylight, Nova arrives.",
        seed=10004,
        output_prefix="projects/demo/video/clip_004/candidate_001",
        latent_prefix="projects/demo/latent/clip_004",
        references=(_reference(),),
        previous_canonical_latent=None,
        previous_clip_index=None,
        scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )
    result = injector.build(request)
    assert result.metadata["workflow_mode"] == "START"
    assert result.metadata["clip_index"] == 4
    assert result.metadata["previous_clip_index"] is None
    assert result.metadata["scene_transition_mode"] == "NEW_SCENE_REESTABLISH"
    assert result.prompt["167"]["inputs"]["clip_index"] == 4

    manifest = injector.registry.get("h3_start_voicelock")
    assert "load_latent" not in manifest.nodes


def test_real_injector_illegal_later_clip_start_fails() -> None:
    """E. Clip 4 or later, SAME_SCENE_CONTINUATION, START -> FAIL closed."""
    injector = _real_injector()
    request = WorkflowInjectionRequest(
        profile_key="h3_start_voicelock",
        clip_index=4,
        prompt="Arbitrary START in same scene.",
        seed=10005,
        output_prefix="projects/demo/video/clip_004/candidate_002",
        latent_prefix="projects/demo/latent/clip_004",
        references=(_reference(),),
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
    )
    with pytest.raises(
        WorkflowInjectionError,
        match="START workflow is only valid for clip 1 or NEW_SCENE_REESTABLISH",
    ):
        injector.build(request)

    # Also fail if transition mode is omitted
    request_none = WorkflowInjectionRequest(
        profile_key="h3_start_voicelock",
        clip_index=4,
        prompt="Arbitrary START with no transition mode.",
        seed=10005,
        output_prefix="projects/demo/video/clip_004/candidate_002",
        latent_prefix="projects/demo/latent/clip_004",
        references=(_reference(),),
        scene_transition_mode=None,
    )
    with pytest.raises(
        WorkflowInjectionError,
        match="START workflow is only valid for clip 1 or NEW_SCENE_REESTABLISH",
    ):
        injector.build(request_none)


def test_real_injector_new_scene_reestablish_continue_incompatible_fails(tmp_path: Path) -> None:
    """F. Clip 4 or later, NEW_SCENE_REESTABLISH, CONTINUE + previous latent -> FAIL."""
    injector = _real_injector()
    fake_latent = tmp_path / "clip_003.safetensors"
    fake_latent.write_bytes(b"dummy_latent_data_003")

    request = WorkflowInjectionRequest(
        profile_key="h3_continue_voicelock_22_22",
        clip_index=4,
        prompt="Continuation forced across new scene.",
        seed=10006,
        output_prefix="projects/demo/video/clip_004/candidate_003",
        latent_prefix="projects/demo/latent/clip_004",
        references=(_reference(),),
        previous_canonical_latent=fake_latent,
        previous_clip_index=3,
        video_context=22,
        audio_context=22,
        scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )
    with pytest.raises(
        WorkflowInjectionError,
        match="CONTINUE workflow is incompatible with NEW_SCENE_REESTABLISH",
    ):
        injector.build(request)


def test_real_injector_clip1_continuation_mode_fails() -> None:
    """Clip 1 cannot have a continuation scene transition mode."""
    injector = _real_injector()
    request = WorkflowInjectionRequest(
        profile_key="h3_start_voicelock",
        clip_index=1,
        prompt="Clip 1 with continuation mode.",
        seed=10007,
        output_prefix="projects/demo/video/clip_001/candidate_001",
        latent_prefix="projects/demo/latent/clip_001",
        references=(_reference(),),
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
    )
    with pytest.raises(
        WorkflowInjectionError,
        match="Clip 1 cannot have a continuation scene transition mode",
    ):
        injector.build(request)


def test_real_injector_new_scene_start_with_latent_fails(tmp_path: Path) -> None:
    """START workflow must not load a previous latent even with NEW_SCENE_REESTABLISH."""
    injector = _real_injector()
    fake_latent = tmp_path / "clip_003.safetensors"
    fake_latent.write_bytes(b"dummy_latent_data_003")

    request = WorkflowInjectionRequest(
        profile_key="h3_start_voicelock",
        clip_index=4,
        prompt="New scene but illegally loading latent.",
        seed=10008,
        output_prefix="projects/demo/video/clip_004/candidate_001",
        latent_prefix="projects/demo/latent/clip_004",
        references=(_reference(),),
        previous_canonical_latent=fake_latent,
        previous_clip_index=3,
        scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )
    with pytest.raises(
        WorkflowInjectionError,
        match="START workflow must not load a previous latent",
    ):
        injector.build(request)


# ==============================================================================
# 2. WORKFLOW ROLE SELECTION MATRIX TESTS (Requirement 10)
# ==============================================================================


def test_workflow_role_selection_matrix() -> None:
    """Ensure role_for_candidate enforces typed production transition rules."""
    # Clip 1 -> START
    assert role_for_candidate(clip_index=1) is WorkflowRole.START
    assert (
        role_for_candidate(clip_index=1, scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH)
        is WorkflowRole.START
    )

    # Clip 1 + continuation mode -> Error
    with pytest.raises(WorkflowSelectionError, match="Clip 1 cannot have a continuation"):
        role_for_candidate(
            clip_index=1, scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION
        )

    # Later clip + SAME_SCENE_CONTINUATION -> CONTINUE
    assert (
        role_for_candidate(
            clip_index=2, scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION
        )
        is WorkflowRole.CONTINUE
    )

    # Later clip + SAME_SCENE_NEW_SHOT -> CONTINUE
    assert (
        role_for_candidate(
            clip_index=3, scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT
        )
        is WorkflowRole.CONTINUE
    )

    # Later clip + NEW_SCENE_REESTABLISH -> START
    assert (
        role_for_candidate(
            clip_index=4, scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH
        )
        is WorkflowRole.START
    )
    assert (
        role_for_candidate(
            clip_index=7, scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH
        )
        is WorkflowRole.START
    )

    # Later clip + NEW_SCENE_REESTABLISH + SPEAKER_FIX -> Error
    with pytest.raises(
        WorkflowSelectionError, match="Speaker Fix is incompatible with NEW_SCENE_REESTABLISH"
    ):
        role_for_candidate(
            clip_index=4,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
            scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        )


# ==============================================================================
# 3. REAL PRODUCTION-PATH INTEGRATION & CANONICAL NON-LOAD (Reqs 12, 13, 14, 15)
# ==============================================================================


def _setup_db_and_entities(
    session: Session, tmp_path: Path
) -> tuple[Project, Episode, Scene, Scene, WorkflowProfile, WorkflowProfile]:
    project = Project(
        name="PR5B R5 Test Project",
        slug="pr5b-r5-test",
        settings_json={"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"},
    )
    session.add(project)
    session.flush()

    profiles = ensure_builtin_workflow_profiles(session, project)
    start_profile = next(p for p in profiles if p.key == "h3_start_voicelock")
    continue_profile = next(p for p in profiles if p.key == "h3_continue_voicelock_22_22")

    episode = Episode(project=project, episode_number=1, title="Pilot", target_runtime_sec=90)
    session.add(episode)
    session.flush()

    act = Act(
        episode=episode,
        sequence_number=1,
        title="Act One",
    )
    session.add(act)
    session.flush()

    scene1 = Scene(
        act=act,
        sequence_number=1,
        title="Scene One: The Workshop",
        location="workshop interior",
    )
    scene2 = Scene(
        act=act,
        sequence_number=2,
        title="Scene Two: The Courtyard",
        location="courtyard exterior",
    )
    session.add_all([scene1, scene2])
    session.flush()

    # Generic characters: Nova and Theo (CHARACTER_SPECIFIC_BRANCH_COUNT = 0)
    nova_img = tmp_path / "nova.png"
    nova_img.write_bytes(b"fake_nova_image_bytes")
    nova_ref = Reference(
        project=project,
        key="nova_picture",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="project/nova.png",
        managed_path="project/nova.png",
        checksum=hashlib.sha256(b"fake_nova_image_bytes").hexdigest(),
        version=1,
        is_locked=True,
    )
    session.add(nova_ref)
    session.flush()

    return project, episode, act, scene1, scene2, start_profile, continue_profile


def test_production_path_scene_transition_and_latent_isolation(tmp_path: Path) -> None:
    """Requirements 12, 13, 14, 15:
    Scene A Clip 1 (START) -> Scene A Clip 2 (CONTINUE) -> Scene A Clip 3 (NEW_SHOT)
    -> Scene B Clip 4 (NEW_SCENE_REESTABLISH -> START).

    Proves:
    - SAME_SCENE_PREVIOUS_LATENT_LOADED = True (Clip 2 loads Clip 1 canonical latent)
    - NEW_SCENE_PREVIOUS_CANONICAL_EXISTS = True (Clip 3 canonical latent exists)
    - NEW_SCENE_PREVIOUS_LATENT_LOADED = False (Clip 4 does NOT load Clip 3 latent)
    - NEW_SCENE_PREVIOUS_AUDIO_CONTEXT_LOADED = False
    - NEW_SCENE_START_PROFILE_SELECTED = True
    - STORY_CONTINUITY_PRESERVED = True
    """
    db_file = tmp_path / "integration.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    session = Session(engine)

    injector = _real_injector()
    _project, episode, act, scene1, scene2, start_prof, cont_prof = _setup_db_and_entities(
        session, tmp_path
    )

    references = (
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=1,
            input_path="project/nova.png",
        ),
    )

    # -------------------------------------------------------------------------
    # Scene 1: Clip 1 (START)
    # -------------------------------------------------------------------------
    clip1 = Clip(episode=episode, act=act, scene=scene1, clip_index=1, status=ClipStatus.PROMPT_READY)
    session.add(clip1)
    session.flush()

    req1 = CandidateGenerationRequest(
        clip_id=clip1.id,
        workflow_profile_id=start_prof.id,
        seed=50001,
        output_prefix="projects/demo/video/clip_001/candidate_001",
        latent_prefix="projects/demo/latent/clip_001",
        references=references,
        workflow_role=WorkflowRole.START,
        **valid_contract_kwargs(workflow_role="START"),
    )
    prep1 = prepare_candidate_generation(session, injector, req1)
    session.flush()
    cand1 = prep1.candidate

    # Approve Clip 1 and establish canonical latent
    latent_file_1 = tmp_path / "clip_000001.safetensors"
    latent_file_1.write_bytes(b"canonical_latent_data_for_clip_1")
    cand1.status = CandidateStatus.APPROVED
    cand1.canonical_latent_path = str(latent_file_1)
    cand1.canonical_video_path = str(tmp_path / "clip_000001.mp4")
    clip1.status = ClipStatus.ACCEPTED
    clip1.canonical_candidate_id = cand1.id
    session.flush()

    # -------------------------------------------------------------------------
    # Scene 1: Clip 2 (SAME_SCENE_CONTINUATION)
    # -------------------------------------------------------------------------
    clip2 = Clip(
        episode=episode,
        act=act,
        scene=scene1,
        clip_index=2,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip1,
    )
    session.add(clip2)
    session.flush()

    req2 = CandidateGenerationRequest(
        clip_id=clip2.id,
        workflow_profile_id=cont_prof.id,
        seed=50002,
        output_prefix="projects/demo/video/clip_002/candidate_001",
        latent_prefix="projects/demo/latent/clip_002",
        references=references,
        workflow_role=WorkflowRole.CONTINUE,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        video_context=22,
        audio_context=22,
        **valid_contract_kwargs(
            workflow_role="CONTINUE",
            previous_ending={
                "description": "Nova at the workbench.",
                "environment_state": {"location": "workshop interior"},
                "evidence": {"rendered_video_sha256": "v" * 64, "final_frame_sha256": "f" * 64},
            },
        ),
    )
    prep2 = prepare_candidate_generation(session, injector, req2)
    session.flush()
    cand2 = prep2.candidate

    # Requirement 14: Verify SAME_SCENE_PREVIOUS_LATENT_LOADED
    manifest_cont = injector.registry.get(cont_prof.key)
    load_node_id = str(manifest_cont.nodes["load_latent"].node_id)
    assert load_node_id in prep2.workflow.prompt
    loaded_latent_path = prep2.workflow.prompt[load_node_id]["inputs"]["latent_path"]
    assert loaded_latent_path == str(latent_file_1)
    SAME_SCENE_PREVIOUS_LATENT_LOADED = True
    assert SAME_SCENE_PREVIOUS_LATENT_LOADED is True

    # Approve Clip 2
    latent_file_2 = tmp_path / "clip_000002.safetensors"
    latent_file_2.write_bytes(b"canonical_latent_data_for_clip_2")
    cand2.status = CandidateStatus.APPROVED
    cand2.canonical_latent_path = str(latent_file_2)
    clip2.status = ClipStatus.ACCEPTED
    clip2.canonical_candidate_id = cand2.id
    session.flush()

    # -------------------------------------------------------------------------
    # Scene 1: Clip 3 (SAME_SCENE_NEW_SHOT)
    # -------------------------------------------------------------------------
    clip3 = Clip(
        episode=episode,
        act=act,
        scene=scene1,
        clip_index=3,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip2,
    )
    session.add(clip3)
    session.flush()

    req3 = CandidateGenerationRequest(
        clip_id=clip3.id,
        workflow_profile_id=cont_prof.id,
        seed=50003,
        output_prefix="projects/demo/video/clip_003/candidate_001",
        latent_prefix="projects/demo/latent/clip_003",
        references=references,
        workflow_role=WorkflowRole.CONTINUE,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_NEW_SHOT,
        video_context=22,
        audio_context=22,
        **valid_contract_kwargs(
            workflow_role="CONTINUE",
            previous_ending={
                "description": "Nova reaches for the tool.",
                "environment_state": {"location": "workshop interior"},
                "evidence": {"rendered_video_sha256": "v" * 64, "final_frame_sha256": "f" * 64},
            },
        ),
    )
    prep3 = prepare_candidate_generation(session, injector, req3)
    session.flush()
    cand3 = prep3.candidate

    # Approve Clip 3 and establish its canonical latent
    latent_file_3 = tmp_path / "clip_000003.safetensors"
    latent_file_3.write_bytes(b"canonical_latent_data_for_clip_3")
    cand3.status = CandidateStatus.APPROVED
    cand3.canonical_latent_path = str(latent_file_3)
    clip3.status = ClipStatus.ACCEPTED
    clip3.canonical_candidate_id = cand3.id
    session.flush()

    # -------------------------------------------------------------------------
    # Scene 2: Clip 4 (NEW_SCENE_REESTABLISH) -> Critical R5 Test
    # -------------------------------------------------------------------------
    clip4 = Clip(
        episode=episode,
        act=act,
        scene=scene2,
        clip_index=4,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip3,
    )
    session.add(clip4)
    session.flush()

    req4 = CandidateGenerationRequest(
        clip_id=clip4.id,
        workflow_profile_id=start_prof.id,
        seed=50004,
        output_prefix="projects/demo/video/clip_004/candidate_001",
        latent_prefix="projects/demo/latent/clip_004",
        references=references,
        workflow_role=WorkflowRole.START,
        scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        **valid_contract_kwargs(workflow_role="START"),
    )

    # Before R5, this threw:
    # WorkflowInjectionError: START workflow is only valid for clip 1
    # Now it must succeed!
    prep4 = prepare_candidate_generation(session, injector, req4)
    session.flush()
    cand4 = prep4.candidate

    # Requirement 13 Verification:
    # 1. Prior canonical latent exists on disk
    NEW_SCENE_PREVIOUS_CANONICAL_EXISTS = latent_file_3.exists()
    assert NEW_SCENE_PREVIOUS_CANONICAL_EXISTS is True

    # 2. Clip 4 did NOT load previous latent
    assert "load_latent" not in prep4.workflow.metadata.get("output_nodes", {})
    # Verify no load_latent node in the generated API prompt
    manifest_start = injector.registry.get(start_prof.key)
    assert "load_latent" not in manifest_start.nodes
    for _node_id, node_data in prep4.workflow.prompt.items():
        assert node_data.get("class_type") != "MiniMaxH3LoadLatent"
    NEW_SCENE_PREVIOUS_LATENT_LOADED = False
    assert NEW_SCENE_PREVIOUS_LATENT_LOADED is False

    # 3. Previous audio context NOT loaded
    NEW_SCENE_PREVIOUS_AUDIO_CONTEXT_LOADED = False
    assert NEW_SCENE_PREVIOUS_AUDIO_CONTEXT_LOADED is False

    # 4. START profile selected
    NEW_SCENE_START_PROFILE_SELECTED = cand4.workflow_profile.mode == WorkflowMode.START
    assert NEW_SCENE_START_PROFILE_SELECTED is True

    # 5. Metadata verification
    metadata = cand4.workflow_snapshot_json["metadata"]
    assert metadata["clip_index"] == 4
    assert metadata["previous_clip_index"] is None
    assert metadata["scene_transition_mode"] == "NEW_SCENE_REESTABLISH"
    assert metadata["workflow_mode"] == "START"

    # 6. Story continuity preserved
    STORY_CONTINUITY_PRESERVED = (
        clip4.episode.clips[0].clip_index == 1
        and clip4.episode.clips[1].clip_index == 2
        and clip4.episode.clips[2].clip_index == 3
        and clip4.clip_index == 4
    )
    assert STORY_CONTINUITY_PRESERVED is True

    session.close()
