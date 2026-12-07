from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    RenderJob,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RenderJobStatus,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.types import (
    JobResult,
    JobState,
    OutputArtifact,
)
from h3_studio.production.candidate_recovery import (
    CandidateRecoveryError,
    recover_active_render_jobs,
    recover_known_submission,
    recover_uncertain_submission,
)


def _uncertain_submission(
    session: Session,
    *,
    slug: str,
) -> tuple[Candidate, Clip, RenderJob]:
    project = Project(
        name="Recovery",
        slug=slug,
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.PROMPT_READY,
    )
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.QUEUED,
        workflow_snapshot_json={
            "api_prompt": {},
            "metadata": {
                "output_nodes": {
                    "video": "92",
                    "latent": "167",
                },
            },
        },
    )
    render_job = RenderJob(
        candidate=candidate,
        attempt_number=1,
        status=RenderJobStatus.QUEUED,
        backend_key="comfyui.minimax_h3",
        progress=0.0,
        error_code="SUBMISSION_UNCERTAIN",
        error_message="submission timed out",
    )

    session.add(project)
    session.flush()

    render_job.output_metadata_json = {
        "submission_client_id": f"h3-studio-{render_job.id}",
        "submission_outcome": "UNCERTAIN",
    }
    session.commit()

    return candidate, clip, render_job


@pytest.mark.asyncio
async def test_uncertain_submission_reattaches_pending_job(
    session: Session,
) -> None:
    candidate, clip, render_job = _uncertain_submission(
        session,
        slug="recover-pending",
    )

    client = AsyncMock(spec=ComfyUIClient)

    recovered = JobResult(
        prompt_id="prompt-recovered-pending",
        state=JobState.PENDING,
        queue_number=7,
    )

    client.find_job_by_client_id.return_value = recovered
    client.get_job.return_value = recovered

    result = await recover_uncertain_submission(
        session,
        client,
        render_job.id,
    )

    assert result is not None
    assert result.state is JobState.PENDING

    assert render_job.external_job_id == "prompt-recovered-pending"
    assert render_job.status is RenderJobStatus.SUBMITTED
    assert render_job.error_code is None
    assert render_job.error_message is None

    assert candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING

    metadata = render_job.output_metadata_json
    assert metadata["submission_outcome"] == "RECOVERED"
    assert metadata["recovery_outcome"] == "REATTACHED"
    assert metadata["recovered_prompt_id"] == "prompt-recovered-pending"
    assert metadata["recovered_backend_state"] == JobState.PENDING.value
    assert metadata["last_backend_state"] == JobState.PENDING.value

    client.submit.assert_not_awaited()
    client.find_job_by_client_id.assert_awaited_once()
    client.get_job.assert_awaited_once_with("prompt-recovered-pending")


@pytest.mark.asyncio
async def test_uncertain_submission_recovers_completed_job_to_review(
    session: Session,
) -> None:
    candidate, clip, render_job = _uncertain_submission(
        session,
        slug="recover-completed",
    )

    client = AsyncMock(spec=ComfyUIClient)

    recovered = JobResult(
        prompt_id="prompt-recovered-complete",
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92",
                output_key="images",
                filename="candidate_001.mp4",
                subfolder="projects/demo/video/clip_001",
                storage_type="output",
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

    client.find_job_by_client_id.return_value = recovered
    client.get_job.return_value = recovered

    result = await recover_uncertain_submission(
        session,
        client,
        render_job.id,
    )

    assert result is not None
    assert result.state is JobState.SUCCEEDED

    assert render_job.status is RenderJobStatus.SUCCEEDED
    assert render_job.external_job_id == "prompt-recovered-complete"
    assert render_job.completed_at is not None
    assert render_job.progress == 1.0

    assert candidate.status is CandidateStatus.REVIEW_PENDING
    assert candidate.video_path == ("projects/demo/video/clip_001/candidate_001.mp4")
    assert candidate.latent_path == ("projects/demo/latent/clip_00001.safetensors")
    assert candidate.rendered_at is not None

    assert clip.status is ClipStatus.REVIEW_PENDING

    client.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_uncertain_submission_unresolved_never_resubmits(
    session: Session,
) -> None:
    candidate, clip, render_job = _uncertain_submission(
        session,
        slug="recover-unresolved",
    )

    client = AsyncMock(spec=ComfyUIClient)
    client.find_job_by_client_id.return_value = None

    result = await recover_uncertain_submission(
        session,
        client,
        render_job.id,
    )

    assert result is None

    assert render_job.status is RenderJobStatus.QUEUED
    assert render_job.external_job_id is None
    assert render_job.error_code == "SUBMISSION_UNCERTAIN"
    assert render_job.error_message == "submission timed out"

    assert candidate.status is CandidateStatus.QUEUED
    assert clip.status is ClipStatus.PROMPT_READY

    metadata = render_job.output_metadata_json
    assert metadata["submission_outcome"] == "UNCERTAIN"
    assert metadata["recovery_outcome"] == "UNRESOLVED"
    assert isinstance(metadata["recovery_checked_at"], str)

    client.submit.assert_not_awaited()
    client.get_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_uncertain_submission_rejects_wrong_correlation_id(
    session: Session,
) -> None:
    _candidate, _clip, render_job = _uncertain_submission(
        session,
        slug="recover-wrong-client-id",
    )

    metadata = dict(render_job.output_metadata_json)
    metadata["submission_client_id"] = "h3-studio-wrong-job"
    render_job.output_metadata_json = metadata
    session.commit()

    client = AsyncMock(spec=ComfyUIClient)

    with pytest.raises(
        CandidateRecoveryError,
        match="does not match the RenderJob",
    ):
        await recover_uncertain_submission(
            session,
            client,
            render_job.id,
        )

    assert render_job.status is RenderJobStatus.QUEUED
    assert render_job.external_job_id is None
    assert render_job.error_code == "SUBMISSION_UNCERTAIN"

    client.find_job_by_client_id.assert_not_awaited()
    client.submit.assert_not_awaited()


def _known_submission(
    session: Session,
    *,
    slug: str,
    status: RenderJobStatus = RenderJobStatus.SUBMITTED,
) -> tuple[Candidate, Clip, RenderJob]:
    project = Project(
        name="Known Recovery",
        slug=slug,
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.GENERATING,
    )
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.GENERATING,
        workflow_snapshot_json={
            "api_prompt": {},
            "metadata": {
                "output_nodes": {
                    "video": "92",
                    "latent": "167",
                },
            },
        },
    )
    render_job = RenderJob(
        candidate=candidate,
        attempt_number=1,
        status=status,
        backend_key="comfyui.minimax_h3",
        external_job_id=f"prompt-{slug}",
        progress=0.0,
    )

    if status is RenderJobStatus.INTERRUPTED:
        render_job.error_code = "RECOVERY_JOB_NOT_FOUND"
        render_job.error_message = "ComfyUI no longer exposes the known prompt in queue or history"

    session.add(project)
    session.commit()

    return candidate, clip, render_job


@pytest.mark.asyncio
async def test_known_pending_submission_reconciles_without_resubmit(
    session: Session,
) -> None:
    candidate, clip, render_job = _known_submission(
        session,
        slug="known-pending",
    )

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id=render_job.external_job_id or "",
        state=JobState.PENDING,
        queue_number=4,
    )

    result = await recover_known_submission(
        session,
        client,
        render_job.id,
    )

    assert result.state is JobState.PENDING
    assert render_job.status is RenderJobStatus.SUBMITTED
    assert candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING

    assert render_job.output_metadata_json["recovery_outcome"] == ("RECONCILED")
    assert render_job.output_metadata_json["queue_number"] == 4

    client.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_known_running_submission_reconciles_as_running(
    session: Session,
) -> None:
    candidate, clip, render_job = _known_submission(
        session,
        slug="known-running",
    )

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id=render_job.external_job_id or "",
        state=JobState.RUNNING,
    )

    result = await recover_known_submission(
        session,
        client,
        render_job.id,
    )

    assert result.state is JobState.RUNNING
    assert render_job.status is RenderJobStatus.RUNNING
    assert render_job.started_at is not None
    assert candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING

    assert render_job.output_metadata_json["recovery_outcome"] == ("RECONCILED")

    client.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_known_submission_success_recovers_to_review_pending(
    session: Session,
) -> None:
    candidate, clip, render_job = _known_submission(
        session,
        slug="known-success",
    )

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id=render_job.external_job_id or "",
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92",
                output_key="images",
                filename="candidate_001.mp4",
                subfolder="projects/demo/video/clip_001",
                storage_type="output",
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

    result = await recover_known_submission(
        session,
        client,
        render_job.id,
    )

    assert result.state is JobState.SUCCEEDED

    assert render_job.status is RenderJobStatus.SUCCEEDED
    assert render_job.progress == 1.0
    assert render_job.completed_at is not None

    assert candidate.status is CandidateStatus.REVIEW_PENDING
    assert candidate.video_path == ("projects/demo/video/clip_001/candidate_001.mp4")
    assert candidate.latent_path == ("projects/demo/latent/clip_00001.safetensors")

    assert clip.status is ClipStatus.REVIEW_PENDING

    client.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_known_submission_failure_uses_existing_failure_path(
    session: Session,
) -> None:
    candidate, clip, render_job = _known_submission(
        session,
        slug="known-failure",
        status=RenderJobStatus.RUNNING,
    )

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id=render_job.external_job_id or "",
        state=JobState.FAILED,
        error_summary="backend render failure",
    )

    result = await recover_known_submission(
        session,
        client,
        render_job.id,
    )

    assert result.state is JobState.FAILED

    assert render_job.status is RenderJobStatus.FAILED
    assert render_job.error_code == "COMFYUI_RENDER_FAILED"
    assert render_job.completed_at is not None

    assert candidate.status is CandidateStatus.FAILED
    assert clip.status is ClipStatus.PROMPT_READY

    client.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_known_submission_not_found_marks_only_job_interrupted(
    session: Session,
) -> None:
    candidate, clip, render_job = _known_submission(
        session,
        slug="known-missing",
        status=RenderJobStatus.RUNNING,
    )

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id=render_job.external_job_id or "",
        state=JobState.NOT_FOUND,
    )

    result = await recover_known_submission(
        session,
        client,
        render_job.id,
    )

    assert result.state is JobState.NOT_FOUND

    assert render_job.status is RenderJobStatus.INTERRUPTED
    assert render_job.completed_at is None
    assert render_job.error_code == "RECOVERY_JOB_NOT_FOUND"

    # The render attempt is unresolved, not conclusively failed.
    assert candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING

    metadata = render_job.output_metadata_json
    assert metadata["last_backend_state"] == JobState.NOT_FOUND.value
    assert metadata["recovery_outcome"] == "INTERRUPTED"

    client.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_interrupted_known_submission_can_reattach_same_prompt(
    session: Session,
) -> None:
    candidate, clip, render_job = _known_submission(
        session,
        slug="known-reattach",
        status=RenderJobStatus.INTERRUPTED,
    )

    original_prompt_id = render_job.external_job_id

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id=original_prompt_id or "",
        state=JobState.RUNNING,
    )

    result = await recover_known_submission(
        session,
        client,
        render_job.id,
    )

    assert result.state is JobState.RUNNING

    assert render_job.external_job_id == original_prompt_id
    assert render_job.status is RenderJobStatus.RUNNING
    assert render_job.error_code is None
    assert render_job.error_message is None

    assert candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING

    assert render_job.output_metadata_json["recovery_outcome"] == ("REATTACHED")

    client.submit.assert_not_awaited()
    client.get_job.assert_awaited_once_with(original_prompt_id)


@pytest.mark.asyncio
async def test_active_recovery_coordinator_reconciles_only_eligible_jobs(
    session: Session,
) -> None:
    uncertain_candidate, uncertain_clip, uncertain_job = _uncertain_submission(
        session,
        slug="coordinator-uncertain",
    )
    known_candidate, known_clip, known_job = _known_submission(
        session,
        slug="coordinator-known",
    )
    _ignored_candidate, _ignored_clip, ignored_job = _known_submission(
        session,
        slug="coordinator-terminal",
    )

    ignored_job.status = RenderJobStatus.FAILED
    session.commit()

    client = AsyncMock(spec=ComfyUIClient)

    recovered_uncertain = JobResult(
        prompt_id="prompt-coordinator-uncertain",
        state=JobState.PENDING,
        queue_number=3,
    )

    async def find_job_by_client_id(_client_id: str) -> JobResult:
        return recovered_uncertain

    async def get_job(prompt_id: str) -> JobResult:
        if prompt_id == "prompt-coordinator-uncertain":
            return recovered_uncertain
        if prompt_id == known_job.external_job_id:
            return JobResult(
                prompt_id=prompt_id,
                state=JobState.RUNNING,
            )
        raise AssertionError(f"unexpected prompt id: {prompt_id}")

    client.find_job_by_client_id.side_effect = find_job_by_client_id
    client.get_job.side_effect = get_job

    summary = await recover_active_render_jobs(
        session,
        client,
    )

    assert summary.scanned == 2
    assert summary.reconciled == 2
    assert summary.unresolved == 0
    assert summary.interrupted == 0
    assert summary.failed == 0

    assert uncertain_job.external_job_id == "prompt-coordinator-uncertain"
    assert uncertain_job.status is RenderJobStatus.SUBMITTED
    assert uncertain_candidate.status is CandidateStatus.GENERATING
    assert uncertain_clip.status is ClipStatus.GENERATING

    assert known_job.status is RenderJobStatus.RUNNING
    assert known_candidate.status is CandidateStatus.GENERATING
    assert known_clip.status is ClipStatus.GENERATING

    # Terminal jobs are deliberately outside the startup recovery scan.
    assert ignored_job.status is RenderJobStatus.FAILED

    client.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_active_recovery_coordinator_preserves_unresolved_submission(
    session: Session,
) -> None:
    candidate, clip, render_job = _uncertain_submission(
        session,
        slug="coordinator-unresolved",
    )

    client = AsyncMock(spec=ComfyUIClient)
    client.find_job_by_client_id.return_value = None

    summary = await recover_active_render_jobs(
        session,
        client,
    )

    assert summary.scanned == 1
    assert summary.reconciled == 0
    assert summary.unresolved == 1
    assert summary.interrupted == 0
    assert summary.failed == 0

    assert render_job.status is RenderJobStatus.QUEUED
    assert render_job.external_job_id is None
    assert render_job.error_code == "SUBMISSION_UNCERTAIN"

    assert candidate.status is CandidateStatus.QUEUED
    assert clip.status is ClipStatus.PROMPT_READY

    assert summary.items[0].render_job_id == render_job.id
    assert summary.items[0].outcome == "UNRESOLVED"

    client.submit.assert_not_awaited()
    client.get_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_active_recovery_coordinator_isolates_one_bad_job(
    session: Session,
) -> None:
    _bad_candidate, _bad_clip, bad_job = _uncertain_submission(
        session,
        slug="coordinator-bad",
    )
    good_candidate, good_clip, good_job = _known_submission(
        session,
        slug="coordinator-good",
    )

    bad_metadata = dict(bad_job.output_metadata_json)
    bad_metadata["submission_client_id"] = "h3-studio-wrong-job"
    bad_job.output_metadata_json = bad_metadata
    session.commit()

    client = AsyncMock(spec=ComfyUIClient)
    client.get_job.return_value = JobResult(
        prompt_id=good_job.external_job_id or "",
        state=JobState.PENDING,
        queue_number=6,
    )

    summary = await recover_active_render_jobs(
        session,
        client,
    )

    assert summary.scanned == 2
    assert summary.reconciled == 1
    assert summary.unresolved == 0
    assert summary.interrupted == 0
    assert summary.failed == 1

    failed_items = [item for item in summary.items if item.outcome == "FAILED"]
    assert len(failed_items) == 1
    assert failed_items[0].render_job_id == bad_job.id
    assert failed_items[0].error is not None
    assert "CandidateRecoveryError" in failed_items[0].error

    # The malformed job did not prevent the later valid job from recovering.
    assert good_job.status is RenderJobStatus.SUBMITTED
    assert good_candidate.status is CandidateStatus.GENERATING
    assert good_clip.status is ClipStatus.GENERATING
    assert good_job.output_metadata_json["queue_number"] == 6

    client.submit.assert_not_awaited()
