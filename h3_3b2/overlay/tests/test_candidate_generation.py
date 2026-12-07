from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from _valid_contract_fixture import (
    mock_workflow_injector as _mock_injector,
)
from _valid_contract_fixture import (
    valid_contract_kwargs as _valid_contract_kwargs,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Entity,
    Episode,
    Project,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    RenderJob,
    Speaker,
    Subject,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    RenderJobStatus,
    RetryAction,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.errors import (
    ComfyUISubmissionRejected,
    ComfyUITimeout,
)
from h3_studio.integrations.comfyui.types import (
    ComfyUIEvent,
    JobResult,
    JobState,
    OutputArtifact,
    PromptSubmission,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    CandidateGenerationRequest,
    prepare_candidate_generation,
    queue_prepared_candidate_generation,
    recompute_candidate_continuity_frames,
    record_candidate_generation_progress,
    submit_prepared_candidate_generation,
    sync_candidate_generation,
)
from h3_studio.production.candidate_retry import (
    production_contract_input_from_parent,
    quality_gate_json_from_parent,
)
from h3_studio.workflows.injector import (
    ReferenceInjection,
)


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


def test_candidate_generation_snapshots_active_reference_preset(session):
    project = Project(name="Snapshot", slug="snapshot-preset")
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=60)
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    entity = Entity(project=project, key="entity_a", display_name="Character A")
    subject = Subject(project=project, entity=entity, key="subject_a", display_name="Subject A")
    speaker = Speaker(
        project=project, subject=subject, entity=entity, key="speaker_a", display_name="Speaker A"
    )
    image = Reference(
        project=project,
        key="image_a",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="managed:image",
        checksum="image",
        is_locked=True,
    )
    audio = Reference(
        project=project,
        key="audio_a",
        media_type=ReferenceMediaType.AUDIO,
        source_uri="managed:audio",
        checksum="audio",
        is_locked=True,
    )
    preset = ReferencePreset(
        project=project,
        key="default",
        display_name="Default",
        version=1,
        is_active=True,
        is_locked=True,
    )
    session.add_all(
        [project, episode, clip, profile, entity, subject, speaker, image, audio, preset]
    )
    session.flush()
    session.add_all(
        [
            ReferencePresetMember(
                preset=preset,
                reference=image,
                subject=subject,
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=1,
                role="CHARACTER_IDENTITY",
            ),
            ReferencePresetMember(
                preset=preset,
                reference=audio,
                subject=subject,
                speaker=speaker,
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=1,
                role="VOICE",
                is_primary_voice=True,
            ),
        ]
    )
    session.flush()
    prepared = prepare_candidate_generation(
        session,
        _mock_injector(workflow_mode="START"),
        CandidateGenerationRequest(
            clip_id=clip.id,
            workflow_profile_id=profile.id,
            seed=123,
            output_prefix="projects/snapshot/video",
            latent_prefix="projects/snapshot/latent",
            **_valid_contract_kwargs(with_dialogue=True, speaker_key="speaker_a"),
            references=(
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE,
                    slot_index=1,
                    input_path="project/image.png",
                ),
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.AUDIO,
                    slot_index=1,
                    input_path="project/audio.wav",
                    speaker_key="speaker_a",
                    is_primary_voice=True,
                    checksum="c" * 64,
                ),
            ),
            reference_preset_id=preset.id,
            # T2-H0C: `build_voice_authority_evidence` (real, live
            # VOICE_AUTHORITY computation) requires a `staging` entry
            # whose `staged_input_path`/`destination_checksum` match the
            # AUDIO reference's own `input_path`/`checksum`, and the mock
            # injector's dynamically-built LoadAudio node already uses
            # `ref.input_path` -- so using the same path/checksum for
            # both the reference and its staging record satisfies real
            # parity without inventing a second, different staged path.
            reference_staging_json={
                "references": [
                    {
                        "slot_kind": "AUDIO",
                        "slot_index": 1,
                        "staged_input_path": "project/audio.wav",
                        "destination_checksum": "c" * 64,
                    },
                ],
            },
        ),
    )
    snapshot = prepared.candidate.workflow_snapshot_json["metadata"]["reference_preset_snapshot"]
    assert snapshot["preset_key"] == "default"
    assert {item["reference_version"] for item in snapshot["members"]} == {1}


def _prepare_start(
    session: Session,
    *,
    slug: str,
) -> tuple[Clip, object]:
    project = Project(name="Generation", slug=slug)
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
    )
    profile = _profile(
        project,
        key="h3_start_voicelock",
        mode=WorkflowMode.START,
    )
    session.add(project)
    session.flush()

    injector = _mock_injector(workflow_mode="START")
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
    queue_prepared_candidate_generation(session, prepared.candidate.id)
    return clip, prepared


def test_prepare_start_candidate_persists_queued_candidate_and_job(
    session: Session,
) -> None:
    project = Project(name="Generation", slug="generation")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
    )
    profile = _profile(
        project,
        key="h3_start_voicelock",
        mode=WorkflowMode.START,
    )
    session.add(project)
    session.flush()

    injector = _mock_injector(workflow_mode="START")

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

    assert prepared.candidate.candidate_number == 1
    assert prepared.candidate.status is CandidateStatus.PREPARED
    assert prepared.render_job.status is RenderJobStatus.CREATED
    assert prepared.render_job.backend_key == "comfyui.minimax_h3"
    assert prepared.render_job.external_job_id is None
    assert prepared.candidate.workflow_snapshot_json["api_prompt"] == prepared.workflow.prompt

    persisted_candidate = session.scalar(
        select(Candidate).where(Candidate.id == prepared.candidate.id)
    )
    persisted_job = session.scalar(select(RenderJob).where(RenderJob.id == prepared.render_job.id))

    assert persisted_candidate is not None
    assert persisted_candidate.status is CandidateStatus.PREPARED
    assert persisted_job is not None
    assert persisted_job.status is RenderJobStatus.CREATED

    build_request = injector.build.call_args.args[0]
    assert build_request.clip_index == 1
    assert build_request.previous_canonical_latent is None
    assert build_request.previous_clip_index is None


def test_candidate_snapshot_records_resolved_workflow_set_and_role(
    session: Session,
) -> None:
    project = Project(name="Snapshot", slug="workflow-snapshot")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    profile = _profile(project, key="h3_start_voicelock", mode=WorkflowMode.START)
    session.add(project)
    session.flush()

    prepared = prepare_candidate_generation(
        session,
        _mock_injector(workflow_mode="START"),
        CandidateGenerationRequest(
            clip_id=clip.id,
            workflow_profile_id=profile.id,
            seed=9876,
            output_prefix="projects/demo/video/clip_001/candidate_001",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
            workflow_set_key="h3_longform_ref2va_fullref_voicelock_16gb",
            workflow_role=WorkflowRole.START,
            **_valid_contract_kwargs(),
        ),
    )

    metadata = prepared.candidate.workflow_snapshot_json["metadata"]
    assert metadata["workflow_set_key"] == "h3_longform_ref2va_fullref_voicelock_16gb"
    assert metadata["workflow_role"] == "START"
    assert metadata["workflow_profile_key"] == "h3_start_voicelock"
    assert prepared.candidate.seed == 9876


def test_prepare_continue_passes_only_approved_canonical_latent_to_injector(
    session: Session,
    tmp_path: Path,
) -> None:
    canonical_latent = tmp_path / "clip_00001.safetensors"
    canonical_latent.touch()

    project = Project(name="Continuation", slug="continuation")
    episode = Episode(project=project, episode_number=1, title="Episode")

    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
    )
    approved = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path="latents/candidates/rejected-looking-name.safetensors",
        canonical_latent_path=str(canonical_latent),
    )
    clip1.canonical_candidate = approved

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip1,
    )

    profile = _profile(
        project,
        key="h3_continue_voicelock_22_22",
        mode=WorkflowMode.CONTINUE,
    )

    session.add(project)
    session.flush()

    injector = _mock_injector(
        workflow_mode="CONTINUE",
        video_context=22,
        audio_context=22,
    )

    prepared = prepare_candidate_generation(
        session,
        injector,
        CandidateGenerationRequest(
            clip_id=clip2.id,
            workflow_profile_id=profile.id,
            seed=99,
            output_prefix="projects/demo/video/clip_002/candidate_001",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
            **_valid_contract_kwargs(
                workflow_role="CONTINUE",
                previous_ending={
                    "description": "The harbor is calm, evening light fading.",
                    "environment_state": {"lighting": "fading evening light"},
                    "evidence": {
                        "rendered_video_sha256": "v" * 64,
                        "final_frame_sha256": "f" * 64,
                    },
                },
            ),
        ),
    )

    build_request = injector.build.call_args.args[0]

    assert build_request.previous_clip_index == 1
    assert build_request.previous_canonical_latent == canonical_latent
    assert prepared.candidate.video_context == 22
    assert prepared.candidate.audio_context == 22


def test_speaker_fix_snapshot_changes_only_allowed_workflow_context(
    session: Session,
    tmp_path: Path,
) -> None:
    canonical_latent = tmp_path / "clip_00001.safetensors"
    canonical_latent.touch()
    project = Project(
        name="Speaker fix",
        slug="speaker-fix",
        settings_json={"workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb"},
    )
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
    canonical = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        canonical_latent_path=str(canonical_latent),
    )
    clip1.canonical_candidate = canonical
    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip1,
    )
    normal_profile = _profile(
        project,
        key="h3_continue_voicelock_22_22",
        mode=WorkflowMode.CONTINUE,
    )
    speaker_fix_profile = _profile(
        project,
        key="h3_continue_voicelock_22_5",
        mode=WorkflowMode.CONTINUE,
    )
    # T2-H0C: the retry request's `prompt`/`clip_spec_json` must stay
    # BYTE-IDENTICAL to the parent's (that's exactly what this test
    # verifies -- SPEAKER_FIX_5CTX changes only allowed workflow
    # context) AND must independently satisfy T2-H0A's real-compiler
    # recompile parity. A hand-authored literal like "same final prompt"
    # can never satisfy both at once, so the parent must carry the same
    # real, legitimately-compiled evidence a real retry would inherit.
    parent_ending = {
        "description": "The harbor is calm, evening light fading.",
        "environment_state": {"lighting": "fading evening light"},
        "evidence": {
            "rendered_video_sha256": "v" * 64,
            "final_frame_sha256": "f" * 64,
        },
    }
    parent_kwargs = _valid_contract_kwargs(
        workflow_role="CONTINUE", previous_ending=parent_ending,
    )
    parent = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REJECTED,
        final_prompt=parent_kwargs["prompt"],
        seed=2468,
        workflow_profile=normal_profile,
        workflow_profile_version=1,
        clip_spec_json=parent_kwargs["clip_spec_json"],
        production_contract_snapshot_json=parent_kwargs["production_contract_json"],
        qc_review_json=parent_kwargs["quality_gate_json"],
        workflow_snapshot_json={
            "api_prompt": {},
            "metadata": {
                "reference_snapshot": [
                    {
                        "slot_kind": "PICTURE",
                        "slot_index": 1,
                        "input_path": "project/subject_v1.png",
                    }
                ]
            },
        },
        video_context=22,
        audio_context=22,
    )
    session.add(project)
    session.flush()

    prepared = prepare_candidate_generation(
        session,
        _mock_injector(
            workflow_mode="CONTINUE",
            video_context=22,
            audio_context=5,
        ),
        CandidateGenerationRequest(
            clip_id=clip2.id,
            workflow_profile_id=speaker_fix_profile.id,
            prompt=parent.final_prompt or "",
            seed=parent.seed or 0,
            output_prefix="projects/demo/video/clip_002/candidate_002",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
            video_context=22,
            audio_context=5,
            workflow_set_key="h3_longform_ref2va_fullref_voicelock_16gb",
            workflow_role=WorkflowRole.SPEAKER_FIX,
            parent_candidate_id=parent.id,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
            clip_spec_json=parent.clip_spec_json,
            # T2-H0C: mirror the real SPEAKER_FIX_5CTX production path
            # (api/routes/overrides.py), which derives contract input
            # from the SAME shared helpers REROLL uses -- the parent's
            # own real, already-evaluated evidence, not fresh data.
            production_contract_json=production_contract_input_from_parent(parent),
            quality_gate_json=quality_gate_json_from_parent(parent),
        ),
    )

    metadata = prepared.candidate.workflow_snapshot_json["metadata"]
    assert prepared.candidate.parent_candidate_id == parent.id
    assert prepared.candidate.final_prompt == parent.final_prompt
    assert prepared.candidate.seed == parent.seed
    assert prepared.candidate.clip_spec_json == parent.clip_spec_json
    assert prepared.candidate.workflow_profile_id == speaker_fix_profile.id
    assert prepared.candidate.video_context == 22
    assert prepared.candidate.audio_context == 5
    assert metadata["workflow_role"] == "SPEAKER_FIX"
    assert metadata["workflow_profile_key"] == "h3_continue_voicelock_22_5"
    build_request = prepared.workflow
    assert build_request.metadata["video_context"] == 22
    assert build_request.metadata["audio_context"] == 5


def test_invalid_clip_state_creates_no_candidate_or_render_job(
    session: Session,
) -> None:
    project = Project(name="Blocked Generation", slug="blocked-generation")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.PLANNED,
    )
    profile = _profile(
        project,
        key="h3_start_voicelock",
        mode=WorkflowMode.START,
    )
    session.add(project)
    session.flush()

    injector = _mock_injector(workflow_mode="START")

    with pytest.raises(CandidateGenerationError, match="PROMPT_READY"):
        prepare_candidate_generation(
            session,
            injector,
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=profile.id,
                prompt="must not render yet",
                seed=1,
                output_prefix="video/candidate",
                latent_prefix="latent/clip",
                references=(_reference(),),
            ),
        )

    assert session.scalar(select(Candidate)) is None
    assert session.scalar(select(RenderJob)) is None
    injector.build.assert_not_called()


@pytest.mark.asyncio
async def test_submit_success_persists_external_job_and_generation_states(
    session: Session,
) -> None:
    clip, prepared = _prepare_start(session, slug="submission-success")

    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(
        prompt_id="prompt-123",
        queue_number=7,
    )

    submission = await submit_prepared_candidate_generation(
        session,
        client,
        prepared,
    )

    expected_client_id = f"h3-studio-{prepared.render_job.id}"

    assert submission.prompt_id == "prompt-123"
    client.submit.assert_awaited_once_with(
        prepared.workflow.prompt,
        client_id=expected_client_id,
    )

    assert prepared.candidate.status is CandidateStatus.GENERATING
    assert prepared.render_job.status is RenderJobStatus.SUBMITTED
    assert prepared.render_job.external_job_id == "prompt-123"
    assert prepared.render_job.submitted_at is not None
    assert prepared.render_job.output_metadata_json["submission_client_id"] == expected_client_id
    assert clip.status is ClipStatus.GENERATING


@pytest.mark.asyncio
async def test_successful_submission_cannot_be_submitted_twice(
    session: Session,
) -> None:
    _clip, prepared = _prepare_start(session, slug="no-double-submit")

    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(prompt_id="prompt-123")

    await submit_prepared_candidate_generation(session, client, prepared)

    with pytest.raises(CandidateGenerationError, match="candidate must be QUEUED"):
        await submit_prepared_candidate_generation(session, client, prepared)

    assert client.submit.await_count == 1


@pytest.mark.asyncio
async def test_explicit_submission_rejection_marks_attempt_failed(
    session: Session,
) -> None:
    clip, prepared = _prepare_start(session, slug="submission-rejected")

    client = AsyncMock(spec=ComfyUIClient)
    client.submit.side_effect = ComfyUISubmissionRejected(400, ("138",))

    with pytest.raises(ComfyUISubmissionRejected):
        await submit_prepared_candidate_generation(session, client, prepared)

    assert prepared.candidate.status is CandidateStatus.FAILED
    assert prepared.render_job.status is RenderJobStatus.FAILED
    assert prepared.render_job.external_job_id is None
    assert prepared.render_job.error_code == "SUBMISSION_REJECTED"
    assert prepared.render_job.output_metadata_json["node_error_ids"] == ["138"]
    assert clip.status is ClipStatus.PROMPT_READY


@pytest.mark.asyncio
async def test_uncertain_submission_is_not_automatically_retried(
    session: Session,
) -> None:
    clip, prepared = _prepare_start(session, slug="submission-uncertain")

    client = AsyncMock(spec=ComfyUIClient)
    client.submit.side_effect = ComfyUITimeout("submission timed out")

    with pytest.raises(ComfyUITimeout):
        await submit_prepared_candidate_generation(session, client, prepared)

    expected_client_id = f"h3-studio-{prepared.render_job.id}"

    assert prepared.candidate.status is CandidateStatus.QUEUED
    assert prepared.render_job.status is RenderJobStatus.QUEUED
    assert prepared.render_job.external_job_id is None
    assert prepared.render_job.error_code == "SUBMISSION_UNCERTAIN"
    assert prepared.render_job.output_metadata_json["submission_client_id"] == expected_client_id
    assert prepared.render_job.output_metadata_json["submission_outcome"] == "UNCERTAIN"
    assert clip.status is ClipStatus.PROMPT_READY

    with pytest.raises(CandidateGenerationError, match="recovery is required"):
        await submit_prepared_candidate_generation(session, client, prepared)

    assert client.submit.await_count == 1


async def _submitted_start(
    session: Session,
    *,
    slug: str,
) -> tuple[Clip, object, AsyncMock]:
    clip, prepared = _prepare_start(session, slug=slug)
    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(
        prompt_id=f"prompt-{slug}",
        queue_number=1,
    )
    await submit_prepared_candidate_generation(
        session,
        client,
        prepared,
    )
    return clip, prepared, client


@pytest.mark.asyncio
async def test_sync_pending_preserves_generating_state(
    session: Session,
) -> None:
    clip, prepared, client = await _submitted_start(
        session,
        slug="sync-pending",
    )

    client.get_job.return_value = JobResult(
        prompt_id=prepared.render_job.external_job_id or "",
        state=JobState.PENDING,
        queue_number=4,
    )

    result = await sync_candidate_generation(
        session,
        client,
        prepared.render_job.id,
    )

    assert result.state is JobState.PENDING
    assert prepared.render_job.status is RenderJobStatus.SUBMITTED
    assert prepared.candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING
    assert prepared.render_job.output_metadata_json["queue_number"] == 4


@pytest.mark.asyncio
async def test_sync_running_marks_render_job_running(
    session: Session,
) -> None:
    clip, prepared, client = await _submitted_start(
        session,
        slug="sync-running",
    )

    client.get_job.return_value = JobResult(
        prompt_id=prepared.render_job.external_job_id or "",
        state=JobState.RUNNING,
    )

    await sync_candidate_generation(
        session,
        client,
        prepared.render_job.id,
    )

    assert prepared.render_job.status is RenderJobStatus.RUNNING
    assert prepared.render_job.started_at is not None
    assert prepared.candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING


@pytest.mark.asyncio
async def test_sync_success_collects_semantic_video_and_latent_outputs(
    session: Session,
) -> None:
    clip, prepared, client = await _submitted_start(
        session,
        slug="sync-success",
    )

    client.get_job.return_value = JobResult(
        prompt_id=prepared.render_job.external_job_id or "",
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92",
                output_key="images",
                filename="candidate_001.mp4",
                subfolder="projects/demo/video/clip_001",
                storage_type="output",
                metadata={"format": "video/h264-mp4"},
            ),
            OutputArtifact(
                node_id="167",
                output_key="latents",
                filename="clip_00001.safetensors",
                subfolder="projects/demo/latent",
                storage_type="output",
            ),
        ),
    )

    result = await sync_candidate_generation(
        session,
        client,
        prepared.render_job.id,
    )

    assert result.state is JobState.SUCCEEDED

    assert prepared.render_job.status is RenderJobStatus.SUCCEEDED
    assert prepared.render_job.progress == 1.0
    assert prepared.render_job.completed_at is not None

    assert prepared.candidate.status is CandidateStatus.REVIEW_PENDING
    assert prepared.candidate.rendered_at is not None
    assert prepared.candidate.video_path == ("projects/demo/video/clip_001/candidate_001.mp4")
    assert prepared.candidate.latent_path == ("projects/demo/latent/clip_00001.safetensors")

    assert prepared.candidate.output_metadata_json["video_artifact"]["node_id"] == "92"
    assert prepared.candidate.output_metadata_json["latent_artifact"]["node_id"] == "167"

    assert clip.status is ClipStatus.REVIEW_PENDING


@pytest.mark.asyncio
async def test_sync_backend_failure_returns_clip_to_prompt_ready(
    session: Session,
) -> None:
    clip, prepared, client = await _submitted_start(
        session,
        slug="sync-failed",
    )

    client.get_job.return_value = JobResult(
        prompt_id=prepared.render_job.external_job_id or "",
        state=JobState.FAILED,
        error_summary="sampler failed",
    )

    result = await sync_candidate_generation(
        session,
        client,
        prepared.render_job.id,
    )

    assert result.state is JobState.FAILED
    assert prepared.render_job.status is RenderJobStatus.FAILED
    assert prepared.render_job.error_code == "COMFYUI_RENDER_FAILED"
    assert prepared.candidate.status is CandidateStatus.FAILED
    assert clip.status is ClipStatus.PROMPT_READY


@pytest.mark.asyncio
async def test_sync_success_without_latent_is_not_reviewable(
    session: Session,
) -> None:
    clip, prepared, client = await _submitted_start(
        session,
        slug="missing-latent",
    )

    client.get_job.return_value = JobResult(
        prompt_id=prepared.render_job.external_job_id or "",
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92",
                output_key="images",
                filename="candidate_001.mp4",
                subfolder="projects/demo/video",
                storage_type="output",
            ),
        ),
    )

    result = await sync_candidate_generation(
        session,
        client,
        prepared.render_job.id,
    )

    assert result.state is JobState.SUCCEEDED
    assert prepared.render_job.status is RenderJobStatus.FAILED
    assert prepared.render_job.error_code == "OUTPUT_VALIDATION_FAILED"
    assert prepared.candidate.status is CandidateStatus.FAILED
    assert prepared.candidate.video_path is None
    assert prepared.candidate.latent_path is None
    assert clip.status is ClipStatus.PROMPT_READY


@pytest.mark.asyncio
async def test_progress_event_marks_submitted_job_running_and_persists_ratio(
    session: Session,
) -> None:
    clip, prepared, _client = await _submitted_start(
        session,
        slug="progress-valid",
    )

    accepted = record_candidate_generation_progress(
        session,
        prepared.render_job.id,
        ComfyUIEvent(
            event_type="progress",
            prompt_id=prepared.render_job.external_job_id,
            node_id="123",
            value=4,
            maximum=20,
        ),
    )

    assert accepted is True
    assert prepared.render_job.status is RenderJobStatus.RUNNING
    assert prepared.render_job.started_at is not None
    assert prepared.render_job.progress == pytest.approx(0.2)
    assert prepared.candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING

    metadata = prepared.render_job.output_metadata_json
    assert metadata["progress_semantics"] == "latest_node_ratio"
    assert metadata["progress_node_id"] == "123"
    assert metadata["progress_value"] == 4
    assert metadata["progress_maximum"] == 20


@pytest.mark.asyncio
async def test_progress_event_for_other_prompt_is_ignored(
    session: Session,
) -> None:
    _clip, prepared, _client = await _submitted_start(
        session,
        slug="progress-other-prompt",
    )

    accepted = record_candidate_generation_progress(
        session,
        prepared.render_job.id,
        ComfyUIEvent(
            event_type="progress",
            prompt_id="different-prompt-id",
            node_id="123",
            value=10,
            maximum=20,
        ),
    )

    assert accepted is False
    assert prepared.render_job.status is RenderJobStatus.SUBMITTED
    assert prepared.render_job.progress == 0.0


@pytest.mark.asyncio
async def test_non_progress_event_is_ignored(
    session: Session,
) -> None:
    _clip, prepared, _client = await _submitted_start(
        session,
        slug="progress-non-progress",
    )

    accepted = record_candidate_generation_progress(
        session,
        prepared.render_job.id,
        ComfyUIEvent(
            event_type="executing",
            prompt_id=prepared.render_job.external_job_id,
            node_id="123",
        ),
    )

    assert accepted is False
    assert prepared.render_job.status is RenderJobStatus.SUBMITTED
    assert prepared.render_job.progress == 0.0


@pytest.mark.parametrize(
    ("value", "maximum"),
    [
        (-1.0, 10.0),
        (11.0, 10.0),
        (1.0, 0.0),
        (1.0, -10.0),
    ],
)
@pytest.mark.asyncio
async def test_invalid_progress_event_is_rejected_without_db_update(
    session: Session,
    value: float,
    maximum: float,
) -> None:
    _clip, prepared, _client = await _submitted_start(
        session,
        slug=f"invalid-progress-{value}-{maximum}",
    )

    with pytest.raises(CandidateGenerationError, match="progress event"):
        record_candidate_generation_progress(
            session,
            prepared.render_job.id,
            ComfyUIEvent(
                event_type="progress",
                prompt_id=prepared.render_job.external_job_id,
                node_id="123",
                value=value,
                maximum=maximum,
            ),
        )

    assert prepared.render_job.status is RenderJobStatus.SUBMITTED
    assert prepared.render_job.progress == 0.0


@pytest.mark.asyncio
async def test_terminal_render_job_ignores_late_progress_event(
    session: Session,
) -> None:
    clip, prepared, _client = await _submitted_start(
        session,
        slug="late-progress",
    )

    prepared.render_job.status = RenderJobStatus.SUCCEEDED
    prepared.render_job.progress = 1.0
    prepared.candidate.status = CandidateStatus.REVIEW_PENDING
    clip.status = ClipStatus.REVIEW_PENDING
    session.commit()

    accepted = record_candidate_generation_progress(
        session,
        prepared.render_job.id,
        ComfyUIEvent(
            event_type="progress",
            prompt_id=prepared.render_job.external_job_id,
            node_id="late-node",
            value=1,
            maximum=2,
        ),
    )

    assert accepted is False
    assert prepared.render_job.status is RenderJobStatus.SUCCEEDED
    assert prepared.render_job.progress == 1.0
    assert prepared.candidate.status is CandidateStatus.REVIEW_PENDING
    assert clip.status is ClipStatus.REVIEW_PENDING


def test_duplicate_prepare_is_rejected_without_creating_second_attempt(
    session: Session,
) -> None:
    clip, prepared = _prepare_start(
        session,
        slug="duplicate-prepare",
    )

    injector = _mock_injector(workflow_mode="START")

    with pytest.raises(
        CandidateGenerationError,
        match="already has an active candidate",
    ):
        prepare_candidate_generation(
            session,
            injector,
            CandidateGenerationRequest(
                clip_id=clip.id,
                workflow_profile_id=prepared.candidate.workflow_profile_id,
                prompt="duplicate network request",
                seed=43,
                output_prefix=("projects/demo/video/clip_001/candidate_002"),
                latent_prefix="projects/demo/latent/clip",
                references=(_reference(),),
            ),
        )

    candidates = session.scalars(select(Candidate).where(Candidate.clip_id == clip.id)).all()
    jobs = session.scalars(
        select(RenderJob).join(Candidate).where(Candidate.clip_id == clip.id)
    ).all()

    assert len(candidates) == 1
    assert len(jobs) == 1
    assert candidates[0].id == prepared.candidate.id
    assert jobs[0].id == prepared.render_job.id
    injector.build.assert_not_called()


@pytest.mark.asyncio
async def test_failed_candidate_allows_next_candidate_number(
    session: Session,
) -> None:
    clip, prepared = _prepare_start(
        session,
        slug="retry-after-failure",
    )

    client = AsyncMock(spec=ComfyUIClient)
    client.submit.side_effect = ComfyUISubmissionRejected(400, ("138",))

    with pytest.raises(ComfyUISubmissionRejected):
        await submit_prepared_candidate_generation(
            session,
            client,
            prepared,
        )

    assert prepared.candidate.status is CandidateStatus.FAILED
    assert clip.status is ClipStatus.PROMPT_READY

    injector = _mock_injector(workflow_mode="START")

    retry = prepare_candidate_generation(
        session,
        injector,
        CandidateGenerationRequest(
            clip_id=clip.id,
            workflow_profile_id=prepared.candidate.workflow_profile_id,
            seed=44,
            output_prefix="projects/demo/video/clip_001/candidate_002",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
            **_valid_contract_kwargs(),
        ),
    )

    assert retry.candidate.candidate_number == 2
    assert retry.candidate.status is CandidateStatus.PREPARED
    assert retry.render_job.status is RenderJobStatus.CREATED
    assert retry.render_job.external_job_id is None


@pytest.mark.asyncio
async def test_sync_success_derives_h3_latent_when_history_omits_string_output(
    session: Session,
) -> None:
    clip, prepared, client = await _submitted_start(
        session,
        slug="sync-h3-latent-history-omitted",
    )

    snapshot = dict(prepared.candidate.workflow_snapshot_json)

    api_prompt = dict(snapshot["api_prompt"])
    api_prompt["167"] = {
        "class_type": "MiniMaxH3MotionContextSaveLatent",
        "inputs": {
            "latent": ["129", 0],
            "filename_prefix": ("projects/demo/latent/clip"),
            "clip_index": 1,
        },
    }

    metadata = dict(snapshot["metadata"])
    metadata["output_nodes"] = {
        "video": "92",
        "latent": "167",
    }

    prepared.candidate.workflow_snapshot_json = {
        "api_prompt": api_prompt,
        "metadata": metadata,
    }

    session.commit()

    client.get_job.return_value = JobResult(
        prompt_id=(prepared.render_job.external_job_id or ""),
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92",
                output_key="images",
                filename="candidate_001_00001_.mp4",
                subfolder=("projects/demo/video/clip_001"),
                storage_type="output",
            ),
        ),
    )

    result = await sync_candidate_generation(
        session,
        client,
        prepared.render_job.id,
    )

    assert result.state is JobState.SUCCEEDED

    assert prepared.candidate.status is CandidateStatus.REVIEW_PENDING

    assert prepared.candidate.latent_path == "projects/demo/latent/clip_00001.safetensors"

    latent_metadata = prepared.candidate.output_metadata_json["latent_artifact"]

    assert latent_metadata["node_id"] == "167"
    assert latent_metadata["output_key"] == "latent_path"
    assert latent_metadata["filename"] == "clip_00001.safetensors"
    assert latent_metadata["subfolder"] == "projects/demo/latent"
    assert latent_metadata["metadata"]["resolution"] == "deterministic_h3_save_latent_contract"
    assert latent_metadata["metadata"]["history_reported"] is False

    assert clip.status is ClipStatus.REVIEW_PENDING


def _make_short_video(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=64x64:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=1",
            "-c:v", "libx264", "-c:a", "aac", "-shortest",
            str(path),
        ],
        capture_output=True, check=True, timeout=30,
    )


def test_recompute_candidate_continuity_frames_recovers_real_video(
    session: Session, tmp_path: Path
) -> None:
    """F15-G2 Q7/Q8: a transient extraction failure at render time (e.g.
    the ComfyUI output not yet flushed) can leave frame_evidence_status=
    FAILED with an otherwise-valid raw video already on disk (this exact
    real shape was found on Q7's destination Candidate). Retrying against
    the real file must recover COMPLETE evidence with real sha256 hashes,
    not fabricate anything."""
    output_root = tmp_path / "comfyui_output"
    relative = Path("h3_studio/candidates/clip_099/candidate_001_00001_.mp4")
    video_abs = output_root / relative
    video_abs.parent.mkdir(parents=True)
    _make_short_video(video_abs)

    evidence_root = tmp_path / "candidate_evidence"

    project = Project(name="Recompute", slug="recompute-frames")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path=relative.as_posix(),
        output_metadata_json={
            "continuity_frames": {},
            "frame_evidence_status": "FAILED",
            "frame_extraction_error": None,
        },
    )
    session.add(project)
    session.flush()

    result = recompute_candidate_continuity_frames(
        candidate, output_root=output_root, evidence_root=evidence_root
    )

    assert result is not None
    assert result["frame_evidence_status"] == "COMPLETE"
    assert result["frame_extraction_error"] is None
    assert result["rendered_video_sha256"]
    assert result["final_frame_sha256"]
    for percent in (0, 25, 50, 75, 100):
        assert result["continuity_frames"][f"frame_{percent:03d}_sha256"]


def test_recompute_candidate_continuity_frames_missing_video_returns_none(
    session: Session, tmp_path: Path
) -> None:
    output_root = tmp_path / "comfyui_output"
    output_root.mkdir()
    evidence_root = tmp_path / "candidate_evidence"

    project = Project(name="Recompute2", slug="recompute-frames-missing")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="h3_studio/candidates/clip_099/does_not_exist.mp4",
    )
    session.add(project)
    session.flush()

    result = recompute_candidate_continuity_frames(
        candidate, output_root=output_root, evidence_root=evidence_root
    )

    assert result is None
