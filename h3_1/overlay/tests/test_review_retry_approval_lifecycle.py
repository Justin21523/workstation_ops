from __future__ import annotations

from pathlib import Path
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
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    WorkflowMode,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.types import (
    JobResult,
    JobState,
    OutputArtifact,
    PromptSubmission,
)
from h3_studio.production.candidate_approval import (
    CandidateApprovalObservation,
    approve_candidate,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    prepare_candidate_generation,
    queue_prepared_candidate_generation,
    submit_prepared_candidate_generation,
    sync_candidate_generation,
)
from h3_studio.production.candidate_review import reject_candidate
from h3_studio.production.canonical_storage import CanonicalStorage
from h3_studio.workflows.injector import (
    ReferenceInjection,
)


def _reference() -> ReferenceInjection:
    return ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE,
        slot_index=1,
        input_path="project/subject_v1.png",
    )


def _request(
    clip: Clip,
    profile: WorkflowProfile,
    *,
    candidate_number: int,
) -> CandidateGenerationRequest:
    return CandidateGenerationRequest(
        clip_id=clip.id,
        workflow_profile_id=profile.id,
        seed=1000 + candidate_number,
        output_prefix=(f"projects/demo/video/clip_001/candidate_{candidate_number:03d}"),
        latent_prefix="projects/demo/latent/clip",
        references=(_reference(),),
        **valid_contract_kwargs(purpose=f"validated retry candidate {candidate_number}"),
    )


def _result(
    *,
    prompt_id: str,
    video_filename: str,
) -> JobResult:
    return JobResult(
        prompt_id=prompt_id,
        state=JobState.SUCCEEDED,
        artifacts=(
            OutputArtifact(
                node_id="92",
                output_key="images",
                filename=video_filename,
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


@pytest.mark.asyncio
async def test_reject_retry_then_approve_promotes_only_second_candidate(
    session: Session,
    tmp_path: Path,
) -> None:
    project = Project(
        name="Review Retry Approval",
        slug="review-retry-approval",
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

    client = AsyncMock(spec=ComfyUIClient)
    client.submit.side_effect = (
        PromptSubmission(
            prompt_id="prompt-rejected-001",
            queue_number=1,
        ),
        PromptSubmission(
            prompt_id="prompt-approved-002",
            queue_number=2,
        ),
    )
    client.get_job.side_effect = (
        _result(
            prompt_id="prompt-rejected-001",
            video_filename="candidate_001.mp4",
        ),
        _result(
            prompt_id="prompt-approved-002",
            video_filename="candidate_002.mp4",
        ),
    )

    # ---------------------------------------------------------
    # Candidate #1: generate successfully, then human REJECT.
    # ---------------------------------------------------------

    prepared1 = prepare_candidate_generation(
        session,
        injector,
        _request(
            clip,
            profile,
            candidate_number=1,
        ),
    )
    queue_prepared_candidate_generation(session, prepared1.candidate.id)

    assert prepared1.candidate.candidate_number == 1
    assert prepared1.candidate.status is CandidateStatus.QUEUED

    await submit_prepared_candidate_generation(
        session,
        client,
        prepared1,
    )

    await sync_candidate_generation(
        session,
        client,
        prepared1.render_job.id,
    )

    candidate1_id = prepared1.candidate.id

    session.expire_all()

    candidate1 = session.get(Candidate, candidate1_id)
    persisted_clip = session.get(Clip, clip.id)

    assert candidate1 is not None
    assert persisted_clip is not None

    assert candidate1.status is CandidateStatus.REVIEW_PENDING
    assert persisted_clip.status is ClipStatus.REVIEW_PENDING

    # Materialize the first real render outputs.
    comfyui_output = tmp_path / "comfyui-output"

    rejected_video = (
        comfyui_output / "projects" / "demo" / "video" / "clip_001" / "candidate_001.mp4"
    )
    fixed_latent = comfyui_output / "projects" / "demo" / "latent" / "clip_00001.safetensors"

    rejected_video.parent.mkdir(parents=True)
    fixed_latent.parent.mkdir(parents=True)

    rejected_video.write_bytes(b"rejected-video")
    fixed_latent.write_bytes(b"rejected-h3-av-latent")

    rejected = reject_candidate(
        session,
        candidate1.id,
        reason="Speaker continuity is wrong",
        review_notes="Generate another Candidate.",
    )

    assert rejected.status is CandidateStatus.REJECTED
    assert rejected.rejected_at is not None
    assert persisted_clip.status is ClipStatus.PROMPT_READY

    assert rejected.canonical_video_path is None
    assert rejected.canonical_latent_path is None
    assert persisted_clip.canonical_candidate_id is None

    # ---------------------------------------------------------
    # Candidate #2: retry the SAME Clip through the real 1D API.
    # ---------------------------------------------------------

    prepared2 = prepare_candidate_generation(
        session,
        injector,
        _request(
            persisted_clip,
            profile,
            candidate_number=2,
        ),
    )
    queue_prepared_candidate_generation(session, prepared2.candidate.id)

    assert prepared2.candidate.candidate_number == 2
    assert prepared2.candidate.status is CandidateStatus.QUEUED

    await submit_prepared_candidate_generation(
        session,
        client,
        prepared2,
    )

    await sync_candidate_generation(
        session,
        client,
        prepared2.render_job.id,
    )

    candidate2_id = prepared2.candidate.id

    session.expire_all()

    candidate1 = session.get(Candidate, candidate1_id)
    candidate2 = session.get(Candidate, candidate2_id)
    persisted_clip = session.get(Clip, clip.id)

    assert candidate1 is not None
    assert candidate2 is not None
    assert persisted_clip is not None

    assert candidate1.status is CandidateStatus.REJECTED
    assert candidate2.status is CandidateStatus.REVIEW_PENDING
    assert persisted_clip.status is ClipStatus.REVIEW_PENDING

    assert candidate1.candidate_number == 1
    assert candidate2.candidate_number == 2

    approved_video = (
        comfyui_output / "projects" / "demo" / "video" / "clip_001" / "candidate_002.mp4"
    )
    approved_video.write_bytes(b"approved-video")

    # H3 indexed SaveLatent intentionally reuses the Clip's fixed slot.
    # The retry overwrites Candidate #1's rejected latent bytes.
    fixed_latent.write_bytes(b"approved-h3-av-latent")

    assert candidate1.latent_path == ("projects/demo/latent/clip_00001.safetensors")
    assert candidate2.latent_path == candidate1.latent_path

    # ---------------------------------------------------------
    # Candidate #2: human APPROVE.
    # ---------------------------------------------------------

    storage = CanonicalStorage(
        comfyui_output_root=comfyui_output,
        canonical_video_root=(tmp_path / "studio" / "videos" / "canonical"),
        canonical_latent_root=(tmp_path / "studio" / "latents" / "canonical"),
    )

    approved = approve_candidate(
        session,
        storage,
        candidate2.id,
        observation=CandidateApprovalObservation(
            actual_ending_state={
                "characters": {
                    "S1": {
                        "screen_position": "left",
                        "mouth_state": "closed",
                    },
                    "S2": {
                        "screen_position": "right",
                        "mouth_state": "closed",
                    },
                },
                "story_state": {
                    "goal": "continue from Candidate 2",
                },
            },
            actual_first_speaker="S1",
            actual_last_speaker="S2",
        ),
    )

    assert approved.id == candidate2.id

    session.expire_all()

    candidate1 = session.get(Candidate, candidate1_id)
    candidate2 = session.get(Candidate, candidate2_id)
    persisted_clip = session.get(Clip, clip.id)
    persisted_episode = session.get(Episode, episode.id)

    assert candidate1 is not None
    assert candidate2 is not None
    assert persisted_clip is not None
    assert persisted_episode is not None

    # Candidate history is preserved.
    assert candidate1.status is CandidateStatus.REJECTED
    assert candidate1.rejected_at is not None

    assert candidate2.status is CandidateStatus.APPROVED
    assert candidate2.approved_at is not None

    # Only Candidate #2 becomes canonical authority.
    assert persisted_clip.status is ClipStatus.ACCEPTED
    assert persisted_clip.canonical_candidate_id == candidate2.id
    assert persisted_episode.last_canonical_clip_id == persisted_clip.id

    assert candidate1.canonical_video_path is None
    assert candidate1.canonical_latent_path is None

    assert candidate2.canonical_video_path is not None
    assert candidate2.canonical_latent_path is not None

    canonical_video = Path(candidate2.canonical_video_path)
    canonical_latent = Path(candidate2.canonical_latent_path)

    assert canonical_video.is_file()
    assert canonical_latent.is_file()

    assert canonical_video.read_bytes() == b"approved-video"
    assert canonical_latent.read_bytes() == b"approved-h3-av-latent"

    # Most important retry invariant:
    # the rejected Candidate never becomes a continuation source even though
    # its mutable render-time latent_path is the same fixed H3 slot.
    assert persisted_clip.canonical_candidate_id != candidate1.id
    assert candidate1.canonical_latent_path is None

    assert (
        persisted_clip.actual_ending_state_json["story_state"]["goal"]
        == "continue from Candidate 2"
    )
