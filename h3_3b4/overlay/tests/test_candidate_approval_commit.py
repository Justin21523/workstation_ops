from __future__ import annotations

from pathlib import Path
from typing import NoReturn

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.candidate_approval import (
    CandidateApprovalError,
    CandidateApprovalObservation,
    commit_verified_candidate_approval,
    prepare_candidate_approval,
    promote_candidate_artifacts,
)
from h3_studio.production.canonical_storage import CanonicalStorage


def _prepared_approval(
    session: Session,
    tmp_path: Path,
    *,
    slug: str,
) -> tuple[
    Candidate,
    Clip,
    Episode,
    CanonicalStorage,
    object,
]:
    project = Project(
        name="Approval Commit Project",
        slug=slug,
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Approval Commit Episode",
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
    video_root = tmp_path / "project-storage" / "videos" / "canonical"
    latent_root = tmp_path / "project-storage" / "latents" / "canonical"

    render = comfyui_output / "render"
    render.mkdir(parents=True)

    (render / "candidate.mp4").write_bytes(b"candidate-video")
    (render / "candidate.safetensors").write_bytes(b"candidate-h3-av-latent")

    storage = CanonicalStorage(
        comfyui_output_root=comfyui_output,
        canonical_video_root=video_root,
        canonical_latent_root=latent_root,
    )

    plan = prepare_candidate_approval(
        session,
        candidate.id,
    )
    promotion = promote_candidate_artifacts(
        plan,
        storage,
    )

    return (
        candidate,
        clip,
        episode,
        storage,
        promotion,
    )


def _observation() -> CandidateApprovalObservation:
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
            "camera": {
                "shot": "medium_two_shot",
            },
            "story_state": {
                "goal": "continue the scene",
            },
        },
        actual_first_speaker="S1",
        actual_last_speaker="S2",
    )


def test_commit_verified_approval_persists_canonical_authority(
    session: Session,
    tmp_path: Path,
) -> None:
    _candidate, clip, episode, storage, promotion = _prepared_approval(
        session,
        tmp_path,
        slug="approval-commit-success",
    )

    approved = commit_verified_candidate_approval(
        session,
        promotion,
        storage,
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

    assert persisted_candidate.canonical_video_path == str(promotion.video.canonical_path)
    assert persisted_candidate.canonical_latent_path == str(promotion.latent.canonical_path)

    assert persisted_candidate.approved_at is not None
    assert persisted_clip.accepted_at is not None

    assert persisted_clip.actual_first_speaker == "S1"
    assert persisted_clip.actual_last_speaker == "S2"
    assert persisted_clip.actual_ending_state_json == (_observation().actual_ending_state)

    metadata = persisted_candidate.output_metadata_json["canonical_promotion"]
    assert metadata["video"]["sha256"] == promotion.video.sha256
    assert metadata["latent"]["sha256"] == promotion.latent.sha256

    assert promotion.video.canonical_path.is_file()
    assert promotion.latent.canonical_path.is_file()


def test_exact_repeated_commit_is_idempotent(
    session: Session,
    tmp_path: Path,
) -> None:
    candidate, clip, _episode, storage, promotion = _prepared_approval(
        session,
        tmp_path,
        slug="approval-commit-idempotent",
    )

    first = commit_verified_candidate_approval(
        session,
        promotion,
        storage,
        observation=_observation(),
    )

    first_approved_at = first.approved_at
    first_accepted_at = clip.accepted_at

    second = commit_verified_candidate_approval(
        session,
        promotion,
        storage,
        observation=_observation(),
    )

    assert second.id == candidate.id
    assert second.status is CandidateStatus.APPROVED
    assert second.approved_at == first_approved_at
    assert clip.accepted_at == first_accepted_at

    assert promotion.video.canonical_path.is_file()
    assert promotion.latent.canonical_path.is_file()


def test_conflicting_repeat_does_not_delete_authoritative_canonical_files(
    session: Session,
    tmp_path: Path,
) -> None:
    _candidate, clip, _episode, storage, promotion = _prepared_approval(
        session,
        tmp_path,
        slug="approval-commit-conflict",
    )

    commit_verified_candidate_approval(
        session,
        promotion,
        storage,
        observation=_observation(),
    )

    conflicting = CandidateApprovalObservation(
        actual_ending_state={
            "story_state": {
                "goal": "different reality",
            }
        },
        actual_first_speaker="S1",
        actual_last_speaker="S2",
    )

    with pytest.raises(
        CandidateApprovalError,
        match="different actual ending state",
    ):
        commit_verified_candidate_approval(
            session,
            promotion,
            storage,
            observation=conflicting,
        )

    assert clip.status is ClipStatus.ACCEPTED
    assert promotion.video.canonical_path.is_file()
    assert promotion.latent.canonical_path.is_file()


def test_missing_canonical_file_before_commit_rolls_back_uncommitted_pair(
    session: Session,
    tmp_path: Path,
) -> None:
    candidate, clip, episode, storage, promotion = _prepared_approval(
        session,
        tmp_path,
        slug="approval-missing-canonical",
    )

    promotion.video.canonical_path.unlink()

    with pytest.raises(
        CandidateApprovalError,
        match="filesystem verification failed",
    ):
        commit_verified_candidate_approval(
            session,
            promotion,
            storage,
            observation=_observation(),
        )

    session.expire_all()

    persisted_candidate = session.get(Candidate, candidate.id)
    persisted_clip = session.get(Clip, clip.id)
    persisted_episode = session.get(Episode, episode.id)

    assert persisted_candidate is not None
    assert persisted_clip is not None
    assert persisted_episode is not None

    assert persisted_candidate.status is CandidateStatus.REVIEW_PENDING
    assert persisted_clip.status is ClipStatus.REVIEW_PENDING
    assert persisted_clip.canonical_candidate_id is None
    assert persisted_episode.last_canonical_clip_id is None

    assert not promotion.video.canonical_path.exists()
    assert not promotion.latent.canonical_path.exists()


def test_database_commit_failure_rolls_back_db_and_new_canonical_files(
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate, clip, episode, storage, promotion = _prepared_approval(
        session,
        tmp_path,
        slug="approval-db-failure",
    )

    def fail_commit() -> NoReturn:
        raise RuntimeError("forced commit failure")

    monkeypatch.setattr(session, "commit", fail_commit)

    with pytest.raises(
        CandidateApprovalError,
        match="canonical database commit failed",
    ):
        commit_verified_candidate_approval(
            session,
            promotion,
            storage,
            observation=_observation(),
        )

    session.expire_all()

    persisted_candidate = session.get(Candidate, candidate.id)
    persisted_clip = session.get(Clip, clip.id)
    persisted_episode = session.get(Episode, episode.id)

    assert persisted_candidate is not None
    assert persisted_clip is not None
    assert persisted_episode is not None

    assert persisted_candidate.status is CandidateStatus.REVIEW_PENDING
    assert persisted_clip.status is ClipStatus.REVIEW_PENDING
    assert persisted_clip.canonical_candidate_id is None
    assert persisted_episode.last_canonical_clip_id is None

    assert not promotion.video.canonical_path.exists()
    assert not promotion.latent.canonical_path.exists()
