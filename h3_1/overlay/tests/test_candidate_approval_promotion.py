from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from h3_studio.production.candidate_approval import (
    CandidateApprovalError,
    CandidateApprovalPlan,
    promote_candidate_artifacts,
)
from h3_studio.production.canonical_storage import CanonicalStorage


def _storage(
    tmp_path: Path,
) -> tuple[CanonicalStorage, Path, Path, Path]:
    comfyui_output = tmp_path / "comfyui-output"
    canonical_video = tmp_path / "project" / "videos" / "canonical"
    canonical_latent = tmp_path / "project" / "latents" / "canonical"

    comfyui_output.mkdir(parents=True)

    storage = CanonicalStorage(
        comfyui_output_root=comfyui_output,
        canonical_video_root=canonical_video,
        canonical_latent_root=canonical_latent,
    )

    return (
        storage,
        comfyui_output,
        canonical_video,
        canonical_latent,
    )


def _plan(
    *,
    clip_index: int = 1,
    video_path: str = "render/candidate.mp4",
    latent_path: str = "render/candidate.safetensors",
) -> CandidateApprovalPlan:
    return CandidateApprovalPlan(
        candidate_id=uuid.uuid4(),
        clip_id=uuid.uuid4(),
        episode_id=uuid.uuid4(),
        clip_index=clip_index,
        video_path=video_path,
        latent_path=latent_path,
    )


def test_promote_candidate_artifacts_returns_verified_pair(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, canonical_video, canonical_latent = _storage(tmp_path)

    render = comfyui_output / "render"
    render.mkdir()

    video_source = render / "candidate.mp4"
    latent_source = render / "candidate.safetensors"

    video_source.write_bytes(b"candidate-video")
    latent_source.write_bytes(b"candidate-h3-av-latent")

    plan = _plan(clip_index=12)

    result = promote_candidate_artifacts(
        plan,
        storage,
    )

    assert result.candidate_id == plan.candidate_id
    assert result.clip_id == plan.clip_id
    assert result.episode_id == plan.episode_id
    assert result.clip_index == 12

    # H0D: promote_candidate_artifacts now threads the Clip's Episode
    # identity through to the canonical destination (clip_index alone is
    # only unique within one Episode) -- the destination nests under
    # ep_{episode_id.hex}.
    episode_ns = f"ep_{plan.episode_id.hex}"
    assert result.video.canonical_path == (
        canonical_video / episode_ns / "clip_000012.mp4"
    ).resolve()
    assert result.latent.canonical_path == (
        canonical_latent / episode_ns / "clip_000012.safetensors"
    ).resolve()

    assert result.video.created is True
    assert result.latent.created is True

    assert result.video.canonical_path.read_bytes() == b"candidate-video"
    assert result.latent.canonical_path.read_bytes() == b"candidate-h3-av-latent"

    # Promotion is copy-based; Candidate render history remains.
    assert video_source.read_bytes() == b"candidate-video"
    assert latent_source.read_bytes() == b"candidate-h3-av-latent"


def test_latent_failure_removes_video_created_by_same_attempt(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, canonical_video, canonical_latent = _storage(tmp_path)

    render = comfyui_output / "render"
    render.mkdir()
    (render / "candidate.mp4").write_bytes(b"candidate-video")

    plan = _plan(
        clip_index=2,
        latent_path="render/missing.safetensors",
    )

    with pytest.raises(
        CandidateApprovalError,
        match="canonical artifact promotion failed",
    ):
        promote_candidate_artifacts(
            plan,
            storage,
        )

    assert not (canonical_video / "clip_000002.mp4").exists()
    assert not (canonical_latent / "clip_000002.safetensors").exists()

    # Original Candidate render is untouched.
    assert (render / "candidate.mp4").read_bytes() == b"candidate-video"


def test_latent_failure_does_not_delete_idempotently_reused_video(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, canonical_video, _canonical_latent = _storage(tmp_path)

    render = comfyui_output / "render"
    render.mkdir()

    video_source = render / "candidate.mp4"
    video_source.write_bytes(b"already-verified-video")

    plan = _plan(
        clip_index=3,
        latent_path="render/missing.safetensors",
    )

    # H0D: the real destination nests under this plan's Episode identity.
    existing_canonical = canonical_video / f"ep_{plan.episode_id.hex}" / "clip_000003.mp4"
    existing_canonical.parent.mkdir(parents=True)
    existing_canonical.write_bytes(b"already-verified-video")

    with pytest.raises(
        CandidateApprovalError,
        match="canonical artifact promotion failed",
    ):
        promote_candidate_artifacts(
            plan,
            storage,
        )

    # created=False for the video promotion, so rollback must preserve it.
    assert existing_canonical.is_file()
    assert existing_canonical.read_bytes() == b"already-verified-video"


def test_successful_pair_promotion_is_idempotent(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, _canonical_video, _canonical_latent = _storage(tmp_path)

    render = comfyui_output / "render"
    render.mkdir()

    (render / "candidate.mp4").write_bytes(b"video")
    (render / "candidate.safetensors").write_bytes(b"latent")

    plan = _plan(clip_index=4)

    first = promote_candidate_artifacts(
        plan,
        storage,
    )
    second = promote_candidate_artifacts(
        plan,
        storage,
    )

    assert first.video.created is True
    assert first.latent.created is True

    assert second.video.created is False
    assert second.latent.created is False

    assert second.video.sha256 == first.video.sha256
    assert second.latent.sha256 == first.latent.sha256
