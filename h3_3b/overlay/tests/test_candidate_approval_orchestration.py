from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.candidate_approval import (
    CandidateApprovalError,
    CandidateApprovalObservation,
    approve_candidate,
    prepare_candidate_approval,
    promote_candidate_artifacts,
)
from h3_studio.production.canonical_storage import CanonicalStorage


def _review_pending_candidate(
    session: Session,
    tmp_path: Path,
    *,
    slug: str,
) -> tuple[
    Candidate,
    Clip,
    Episode,
    CanonicalStorage,
    Path,
]:
    project = Project(
        name="Approval Orchestration",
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
        status=ClipStatus.REVIEW_PENDING,
    )
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="render/candidate.mp4",
        latent_path="render/candidate.safetensors",
    )

    session.add(project)
    session.commit()

    comfyui_output = tmp_path / "comfyui-output"
    render = comfyui_output / "render"
    render.mkdir(parents=True)

    (render / "candidate.mp4").write_bytes(b"candidate-video")
    (render / "candidate.safetensors").write_bytes(b"candidate-h3-av-latent")

    storage = CanonicalStorage(
        comfyui_output_root=comfyui_output,
        canonical_video_root=(tmp_path / "studio" / "videos" / "canonical"),
        canonical_latent_root=(tmp_path / "studio" / "latents" / "canonical"),
    )

    return candidate, clip, episode, storage, render


def _observation(
    *,
    goal: str = "continue from approved reality",
) -> CandidateApprovalObservation:
    return CandidateApprovalObservation(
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
                "goal": goal,
            },
        },
        actual_first_speaker="S1",
        actual_last_speaker="S2",
    )


def test_single_call_approval_runs_complete_canonical_flow(
    session: Session,
    tmp_path: Path,
) -> None:
    candidate, clip, episode, storage, _render = _review_pending_candidate(
        session,
        tmp_path,
        slug="single-call-success",
    )

    approved = approve_candidate(
        session,
        storage,
        candidate.id,
        observation=_observation(),
    )

    candidate_id = approved.id
    clip_id = clip.id
    episode_id = episode.id

    session.expire_all()

    persisted_candidate = session.get(Candidate, candidate_id)
    persisted_clip = session.get(Clip, clip_id)
    persisted_episode = session.get(Episode, episode_id)

    assert persisted_candidate is not None
    assert persisted_clip is not None
    assert persisted_episode is not None

    assert persisted_candidate.status is CandidateStatus.APPROVED
    assert persisted_clip.status is ClipStatus.ACCEPTED
    assert persisted_clip.canonical_candidate_id == persisted_candidate.id
    assert persisted_episode.last_canonical_clip_id == persisted_clip.id

    assert persisted_candidate.canonical_video_path is not None
    assert persisted_candidate.canonical_latent_path is not None

    assert Path(persisted_candidate.canonical_video_path).is_file()
    assert Path(persisted_candidate.canonical_latent_path).is_file()


def test_repeated_full_approval_is_idempotent_without_candidate_sources(
    session: Session,
    tmp_path: Path,
) -> None:
    candidate, clip, _episode, storage, render = _review_pending_candidate(
        session,
        tmp_path,
        slug="single-call-idempotent",
    )

    first = approve_candidate(
        session,
        storage,
        candidate.id,
        observation=_observation(),
    )

    first_approved_at = first.approved_at
    first_accepted_at = clip.accepted_at
    canonical_video = Path(first.canonical_video_path or "")
    canonical_latent = Path(first.canonical_latent_path or "")

    # Prove request-level idempotency no longer depends on ComfyUI sources.
    (render / "candidate.mp4").unlink()
    (render / "candidate.safetensors").unlink()

    second = approve_candidate(
        session,
        storage,
        candidate.id,
        observation=_observation(),
    )

    assert second.id == first.id
    assert second.approved_at == first_approved_at
    assert clip.accepted_at == first_accepted_at

    assert canonical_video.is_file()
    assert canonical_latent.is_file()


def test_single_call_resumes_from_preexisting_verified_promotion(
    session: Session,
    tmp_path: Path,
) -> None:
    candidate, clip, episode, storage, _render = _review_pending_candidate(
        session,
        tmp_path,
        slug="single-call-resume-promotion",
    )

    plan = prepare_candidate_approval(
        session,
        candidate.id,
    )
    preexisting = promote_candidate_artifacts(
        plan,
        storage,
    )

    assert preexisting.video.created is True
    assert preexisting.latent.created is True
    assert candidate.status is CandidateStatus.REVIEW_PENDING

    approved = approve_candidate(
        session,
        storage,
        candidate.id,
        observation=_observation(),
    )

    assert approved.status is CandidateStatus.APPROVED
    assert clip.status is ClipStatus.ACCEPTED
    assert episode.last_canonical_clip_id == clip.id

    assert preexisting.video.canonical_path.is_file()
    assert preexisting.latent.canonical_path.is_file()


def test_conflicting_repeated_full_approval_preserves_canonical_authority(
    session: Session,
    tmp_path: Path,
) -> None:
    candidate, clip, _episode, storage, _render = _review_pending_candidate(
        session,
        tmp_path,
        slug="single-call-conflict",
    )

    approved = approve_candidate(
        session,
        storage,
        candidate.id,
        observation=_observation(),
    )

    canonical_video = Path(approved.canonical_video_path or "")
    canonical_latent = Path(approved.canonical_latent_path or "")

    with pytest.raises(
        CandidateApprovalError,
        match="different actual ending state",
    ):
        approve_candidate(
            session,
            storage,
            candidate.id,
            observation=_observation(goal="conflicting reality"),
        )

    assert candidate.status is CandidateStatus.APPROVED
    assert clip.status is ClipStatus.ACCEPTED
    assert canonical_video.is_file()
    assert canonical_latent.is_file()


def test_non_review_candidate_fails_before_any_canonical_promotion(
    session: Session,
    tmp_path: Path,
) -> None:
    project = Project(
        name="Rejected Candidate",
        slug="single-call-rejected",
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
        status=CandidateStatus.REJECTED,
        video_path="render/rejected.mp4",
        latent_path="render/rejected.safetensors",
    )

    session.add(project)
    session.commit()

    comfyui_output = tmp_path / "comfyui-output"
    comfyui_output.mkdir()

    video_root = tmp_path / "studio" / "videos" / "canonical"
    latent_root = tmp_path / "studio" / "latents" / "canonical"

    storage = CanonicalStorage(
        comfyui_output_root=comfyui_output,
        canonical_video_root=video_root,
        canonical_latent_root=latent_root,
    )

    with pytest.raises(
        CandidateApprovalError,
        match="candidate must be REVIEW_PENDING",
    ):
        approve_candidate(
            session,
            storage,
            candidate.id,
            observation=_observation(),
        )

    assert candidate.status is CandidateStatus.REJECTED
    assert clip.status is ClipStatus.PROMPT_READY

    assert not video_root.exists()
    assert not latent_root.exists()
