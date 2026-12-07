from __future__ import annotations

from h3_studio.db.models import Episode, Project
from h3_studio.domain.enums import RetryAction, SceneTransitionMode, WorkflowRole
from h3_studio.production.workflow_selection import (
    WorkflowSelectionError,
    resolve_candidate_workflow,
    resolve_effective_workflow_set,
)
from h3_studio.workflows.capabilities import (
    parse_h3_object_info,
    reconcile_manifest_capability,
)
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.registry import (
    WorkflowSetDefinition,
    WorkflowSetRegistry,
    ensure_builtin_workflow_profiles,
)


def _project_with_episode(settings: dict[str, object]) -> tuple[Project, Episode]:
    project = Project(name="Workflow set", slug="workflow-set", settings_json=settings)
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=660)
    return project, episode


def test_registry_defines_the_validated_h3_family() -> None:
    definition = WorkflowSetRegistry.load_builtin().get("h3_longform_ref2va_fullref_voicelock_16gb")

    assert definition.validation_state == "PRODUCTION_VALIDATED"
    assert definition.roles == {
        WorkflowRole.START: "h3_start_voicelock",
        WorkflowRole.CONTINUE: "h3_continue_voicelock_22_22",
        WorkflowRole.SPEAKER_FIX: "h3_continue_voicelock_22_5",
    }


def test_legacy_profile_resolves_to_workflow_set(session) -> None:
    project, episode = _project_with_episode(
        {"workflow_profile": "CONTINUE — FullRef VoiceLock 22/22"}
    )
    session.add(project)
    session.flush()

    definition, source = resolve_effective_workflow_set(project, episode)

    assert definition.key == "h3_longform_ref2va_fullref_voicelock_16gb"
    assert source == "PROJECT_LEGACY_PROFILE"


def test_explicit_workflow_set_wins_over_legacy_profile(session) -> None:
    project, episode = _project_with_episode(
        {
            "workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb",
            "workflow_profile": "not-a-profile",
        }
    )
    session.add(project)
    session.flush()

    definition, source = resolve_effective_workflow_set(project, episode)

    assert definition.key == "h3_longform_ref2va_fullref_voicelock_16gb"
    assert source == "PROJECT"


def test_role_resolution_is_clip_and_operation_authoritative(session) -> None:
    project, episode = _project_with_episode(
        {"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"}
    )
    session.add(project)
    session.flush()
    profiles = ensure_builtin_workflow_profiles(session, project)

    start = resolve_candidate_workflow(project, episode, clip_index=1, profiles=profiles)
    continuation = resolve_candidate_workflow(project, episode, clip_index=2, profiles=profiles)
    speaker_fix = resolve_candidate_workflow(
        project,
        episode,
        clip_index=2,
        profiles=profiles,
        retry_action=RetryAction.SPEAKER_FIX_5CTX,
    )

    assert (start.role, start.profile.key) == (WorkflowRole.START, "h3_start_voicelock")
    assert (continuation.role, continuation.profile.key) == (
        WorkflowRole.CONTINUE,
        "h3_continue_voicelock_22_22",
    )
    assert (speaker_fix.role, speaker_fix.profile.key) == (
        WorkflowRole.SPEAKER_FIX,
        "h3_continue_voicelock_22_5",
    )


def test_new_scene_reestablish_uses_start_profile_for_later_clip(session) -> None:
    project, episode = _project_with_episode(
        {"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"}
    )
    session.add(project)
    session.flush()
    profiles = ensure_builtin_workflow_profiles(session, project)

    selection = resolve_candidate_workflow(
        project,
        episode,
        clip_index=4,
        profiles=profiles,
        scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
    )

    assert (selection.role, selection.profile.key) == (
        WorkflowRole.START,
        "h3_start_voicelock",
    )


def test_speaker_fix_cannot_be_resolved_for_clip_one(session) -> None:
    project, episode = _project_with_episode(
        {"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"}
    )
    session.add(project)
    session.flush()
    profiles = ensure_builtin_workflow_profiles(session, project)

    try:
        resolve_candidate_workflow(
            project,
            episode,
            clip_index=1,
            profiles=profiles,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
        )
    except WorkflowSelectionError as exc:
        assert "Speaker Fix requires a continuation" in str(exc)
    else:
        raise AssertionError("Speaker Fix must not resolve for Clip 1")


def test_future_validated_set_uses_data_not_selection_filename_logic(session) -> None:
    future = WorkflowSetDefinition(
        schema_version=1,
        key="future_validated_h3",
        display_name="Future validated family",
        description="Fixture-only future family.",
        validation_state="PRODUCTION_VALIDATED",
        roles={
            WorkflowRole.START: "future_start",
            WorkflowRole.CONTINUE: "future_continue",
            WorkflowRole.SPEAKER_FIX: "future_fix",
        },
    )
    registry = WorkflowSetRegistry({future.key: future})

    assert registry.get("future_validated_h3").roles[WorkflowRole.SPEAKER_FIX] == "future_fix"


def test_reconciliation_does_not_promote_paired_av_from_node_maximum() -> None:
    object_info = {
        "MiniMaxH3ReferenceToVideo": {
            "input": {
                "required": {"ref_image_size": ["COMBO", {"options": ["match", "max"]}]},
                "optional": {
                    "ref_images": ["COMFY_AUTOGROW_V3", {"max": 9}],
                    "ref_videos": ["COMFY_AUTOGROW_V3", {"max": 3}],
                    "ref_video_audios": ["COMFY_AUTOGROW_V3", {"max": 3}],
                    "ref_audios": ["COMFY_AUTOGROW_V3", {"max": 3}],
                },
            }
        }
    }
    installed = parse_h3_object_info(object_info)
    start = ManifestRegistry.load_builtin().get("h3_start_voicelock")
    reconciliation = reconcile_manifest_capability(start, installed)

    assert reconciliation.paired_video_audio_slots == 0
    assert reconciliation.paired_video_audio_state == "PARTIAL"
    assert reconciliation.ref_image_size_state == "SUPPORTED"
    assert reconciliation.ref_image_size_options == ("match", "max")


def test_h3_validated_profiles_capability_regression() -> None:
    registry = ManifestRegistry.load_builtin()
    profiles = ["h3_start_voicelock", "h3_continue_voicelock_22_22", "h3_continue_voicelock_22_5"]
    for key in profiles:
        manifest = registry.get(key)
        assert manifest.capabilities.picture_slots == 9, f"{key} should have 9 picture slots"
        assert manifest.capabilities.video_slots == 3, f"{key} should have 3 video slots"
        assert manifest.capabilities.audio_slots == 3, f"{key} should have 3 audio slots"
        assert manifest.capabilities.paired_video_audio_slots == 0, (
            f"{key} should have 0 paired slots"
        )
