from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from _valid_contract_fixture import (
    mock_workflow_injector,
    valid_contract_kwargs,
)
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    RenderJob,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    RenderJobStatus,
    WorkflowMode,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.types import (
    ComfyUIEvent,
    JobResult,
    JobState,
    OutputArtifact,
    PromptSubmission,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    prepare_candidate_generation,
    queue_prepared_candidate_generation,
    record_candidate_generation_progress,
    submit_prepared_candidate_generation,
    sync_candidate_generation,
)
from h3_studio.workflows.injector import (
    ReferenceInjection,
)


@pytest.mark.asyncio
async def test_start_candidate_full_mocked_generation_lifecycle(
    session: Session,
) -> None:
    project = Project(
        name="Lifecycle Project",
        slug="lifecycle-project",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Lifecycle Episode",
    )
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
        purpose="Exercise the complete Milestone 1D START lifecycle",
    )
    profile = WorkflowProfile(
        project=project,
        key="h3_start_voicelock",
        display_name="H3 START Voice Lock",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.START,
        version=1,
        capabilities_json={
            "supports_start": True,
            "supports_continue": False,
            "supports_motion_context": False,
        },
    )

    session.add(project)
    session.flush()

    injector = mock_workflow_injector(workflow_mode="START")

    prepared = prepare_candidate_generation(
        session,
        injector,
        CandidateGenerationRequest(
            clip_id=clip.id,
            workflow_profile_id=profile.id,
            seed=123456,
            output_prefix="projects/demo/video/clip_001/candidate_001",
            latent_prefix="projects/demo/latent/clip",
            references=(
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE,
                    slot_index=1,
                    input_path="project/subject_v1.png",
                ),
            ),
            **valid_contract_kwargs(),
        ),
    )

    assert prepared.candidate.candidate_number == 1
    assert prepared.candidate.status is CandidateStatus.PREPARED
    assert prepared.render_job.status is RenderJobStatus.CREATED
    assert prepared.render_job.external_job_id is None
    assert clip.status is ClipStatus.PROMPT_READY

    client = AsyncMock(spec=ComfyUIClient)
    client.submit.return_value = PromptSubmission(
        prompt_id="prompt-lifecycle-001",
        queue_number=3,
    )

    queue_prepared_candidate_generation(session, prepared.candidate.id)
    submission = await submit_prepared_candidate_generation(
        session,
        client,
        prepared,
    )

    assert submission.prompt_id == "prompt-lifecycle-001"
    assert prepared.candidate.status is CandidateStatus.GENERATING
    assert prepared.render_job.status is RenderJobStatus.SUBMITTED
    assert prepared.render_job.external_job_id == "prompt-lifecycle-001"
    assert clip.status is ClipStatus.GENERATING

    progress_recorded = record_candidate_generation_progress(
        session,
        prepared.render_job.id,
        ComfyUIEvent(
            event_type="progress",
            prompt_id="prompt-lifecycle-001",
            node_id="129",
            value=5,
            maximum=20,
        ),
    )

    assert progress_recorded is True
    assert prepared.render_job.status is RenderJobStatus.RUNNING
    assert prepared.render_job.progress == pytest.approx(0.25)
    assert prepared.render_job.output_metadata_json["progress_semantics"] == "latest_node_ratio"

    client.get_job.return_value = JobResult(
        prompt_id="prompt-lifecycle-001",
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92",
                output_key="images",
                filename="candidate_001.mp4",
                subfolder="projects/demo/video/clip_001",
                storage_type="output",
                metadata={
                    "format": "video/h264-mp4",
                },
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

    candidate_id = prepared.candidate.id
    render_job_id = prepared.render_job.id
    clip_id = clip.id

    session.expire_all()

    persisted_candidate = session.get(Candidate, candidate_id)
    persisted_render_job = session.get(RenderJob, render_job_id)
    persisted_clip = session.get(Clip, clip_id)

    assert persisted_candidate is not None
    assert persisted_render_job is not None
    assert persisted_clip is not None

    assert persisted_candidate.status is CandidateStatus.REVIEW_PENDING
    assert persisted_candidate.video_path == ("projects/demo/video/clip_001/candidate_001.mp4")
    assert persisted_candidate.latent_path == ("projects/demo/latent/clip_00001.safetensors")
    assert persisted_candidate.rendered_at is not None

    assert persisted_render_job.status is RenderJobStatus.SUCCEEDED
    assert persisted_render_job.progress == 1.0
    assert persisted_render_job.external_job_id == "prompt-lifecycle-001"
    assert persisted_render_job.completed_at is not None

    assert persisted_clip.status is ClipStatus.REVIEW_PENDING

    # Milestone 1D must stop before approval/canonical promotion.
    assert persisted_clip.canonical_candidate_id is None
    assert persisted_candidate.canonical_video_path is None
    assert persisted_candidate.canonical_latent_path is None
    assert persisted_candidate.approved_at is None

    injector.build.assert_called_once()
    client.submit.assert_awaited_once()
    client.get_job.assert_awaited_once()
