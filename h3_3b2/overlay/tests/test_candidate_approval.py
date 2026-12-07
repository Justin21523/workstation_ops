from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.candidate_approval import (
    CandidateApprovalError,
    prepare_candidate_approval,
)


def _restricted_source_clip1(project: Project) -> tuple[Episode, Clip, Candidate]:
    """A Clip 1 whose canonical Candidate was only ever approved
    *restricted* (F15-G2 Q7 pattern): raw audio continuation authority is
    FORBIDDEN, only VIDEO_ONLY_AUDIO_RESET may consume it."""
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
    approved1 = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        video_path="video/clip1.mp4",
        latent_path="candidate/clip1.safetensors",
        canonical_video_path="/canonical/clip_000001.mp4",
        canonical_latent_path="/canonical/clip_000001.safetensors",
        qc_review_json={
            "canonical_continuation_restriction": {
                "raw_audio_continuation_authority": "FORBIDDEN",
                "required_continuation_context_strategy": "VIDEO_ONLY_AUDIO_RESET",
                "reason": "VIDEO_ONLY_AUDIO_RESET_RESTRICTED_APPROVAL",
            }
        },
    )
    clip1.canonical_candidate = approved1
    episode.last_canonical_clip = clip1
    return episode, clip1, approved1


def _clip1_review_candidate(
    session: Session,
    *,
    slug: str,
) -> tuple[Episode, Clip, Candidate]:
    project = Project(
        name="Approval Project",
        slug=slug,
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Approval Episode",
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
        video_path="video/rendered_candidate.mp4",
        latent_path="h3/rendered_candidate.safetensors",
    )

    session.add(project)
    session.flush()

    return episode, clip, candidate


def test_prepare_clip1_approval_returns_side_effect_free_plan(
    session: Session,
) -> None:
    episode, clip, candidate = _clip1_review_candidate(
        session,
        slug="approve-plan-clip1",
    )

    plan = prepare_candidate_approval(
        session,
        candidate.id,
    )

    assert plan.candidate_id == candidate.id
    assert plan.clip_id == clip.id
    assert plan.episode_id == episode.id
    assert plan.clip_index == 1
    assert plan.video_path == "video/rendered_candidate.mp4"
    assert plan.latent_path == "h3/rendered_candidate.safetensors"

    # Preflight must not canonicalize anything.
    assert candidate.status is CandidateStatus.REVIEW_PENDING
    assert clip.status is ClipStatus.REVIEW_PENDING
    assert clip.canonical_candidate_id is None
    assert candidate.canonical_video_path is None
    assert candidate.canonical_latent_path is None
    assert episode.last_canonical_clip_id is None


@pytest.mark.parametrize(
    ("video_path", "latent_path", "message"),
    [
        (
            None,
            "h3/candidate.safetensors",
            "no rendered video artifact path",
        ),
        (
            "video/candidate.mp4",
            None,
            "no rendered AV latent artifact path",
        ),
        (
            "   ",
            "h3/candidate.safetensors",
            "no rendered video artifact path",
        ),
        (
            "video/candidate.mp4",
            "   ",
            "no rendered AV latent artifact path",
        ),
    ],
)
def test_prepare_approval_requires_both_rendered_artifact_paths(
    session: Session,
    video_path: str | None,
    latent_path: str | None,
    message: str,
) -> None:
    _episode, _clip, candidate = _clip1_review_candidate(
        session,
        slug=f"missing-artifact-{len(session.new)}",
    )

    candidate.video_path = video_path
    candidate.latent_path = latent_path

    with pytest.raises(
        CandidateApprovalError,
        match=message,
    ):
        prepare_candidate_approval(
            session,
            candidate.id,
        )


def test_prepare_approval_rejects_non_review_pending_candidate(
    session: Session,
) -> None:
    _episode, clip, candidate = _clip1_review_candidate(
        session,
        slug="not-review-pending",
    )

    candidate.status = CandidateStatus.GENERATING
    clip.status = ClipStatus.GENERATING

    with pytest.raises(
        CandidateApprovalError,
        match="candidate must be REVIEW_PENDING",
    ):
        prepare_candidate_approval(
            session,
            candidate.id,
        )


def test_prepare_approval_rejects_existing_canonical_assignment(
    session: Session,
) -> None:
    _episode, clip, candidate = _clip1_review_candidate(
        session,
        slug="already-canonical",
    )

    approved = Candidate(
        clip=clip,
        candidate_number=2,
        status=CandidateStatus.APPROVED,
        latent_path="old/canonical.safetensors",
        canonical_latent_path="/canonical/old.safetensors",
    )
    session.add(approved)
    session.flush()

    clip.canonical_candidate_id = approved.id
    session.flush()

    with pytest.raises(
        CandidateApprovalError,
        match="already has a canonical candidate",
    ):
        prepare_candidate_approval(
            session,
            candidate.id,
        )


def test_prepare_approval_rejects_candidate_with_premature_canonical_path(
    session: Session,
) -> None:
    _episode, _clip, candidate = _clip1_review_candidate(
        session,
        slug="premature-canonical-path",
    )

    candidate.canonical_video_path = "/canonical/clip_000001.mp4"

    with pytest.raises(
        CandidateApprovalError,
        match="must not already have canonical artifacts",
    ):
        prepare_candidate_approval(
            session,
            candidate.id,
        )


def test_clip1_cannot_have_previous_canonical_clip(
    session: Session,
) -> None:
    project = Project(
        name="Invalid Clip 1",
        slug="clip1-previous",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )

    previous = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.ACCEPTED,
    )
    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.REVIEW_PENDING,
        previous_canonical_clip=previous,
    )
    candidate = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="video/candidate.mp4",
        latent_path="h3/candidate.safetensors",
    )

    session.add(project)
    session.flush()

    with pytest.raises(
        CandidateApprovalError,
        match="Clip 1 must not reference",
    ):
        prepare_candidate_approval(
            session,
            candidate.id,
        )


def test_clip2_requires_episode_last_canonical_to_match_explicit_n_minus_one(
    session: Session,
) -> None:
    project = Project(
        name="Sequential Approval",
        slug="sequential-approval",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )

    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
    )
    approved1 = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path="candidate/clip1.safetensors",
        canonical_latent_path="/canonical/clip_000001.safetensors",
    )
    clip1.canonical_candidate = approved1

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.REVIEW_PENDING,
        previous_canonical_clip=clip1,
    )
    candidate2 = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="video/clip2.mp4",
        latent_path="h3/clip2.safetensors",
    )

    session.add(project)
    session.flush()

    # Deliberately leave episode.last_canonical_clip_id unset.
    assert episode.last_canonical_clip_id is None

    with pytest.raises(
        CandidateApprovalError,
        match="episode last canonical clip must match",
    ):
        prepare_candidate_approval(
            session,
            candidate2.id,
        )


def test_clip2_with_exact_approved_n_minus_one_is_valid(
    session: Session,
) -> None:
    project = Project(
        name="Valid Sequential Approval",
        slug="valid-sequential-approval",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )

    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
    )
    approved1 = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path="candidate/clip1.safetensors",
        canonical_latent_path="/canonical/clip_000001.safetensors",
    )
    clip1.canonical_candidate = approved1

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.REVIEW_PENDING,
        previous_canonical_clip=clip1,
    )
    candidate2 = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="video/clip2.mp4",
        latent_path="h3/clip2.safetensors",
    )

    session.add(project)
    session.flush()

    episode.last_canonical_clip = clip1
    session.flush()

    plan = prepare_candidate_approval(
        session,
        candidate2.id,
    )

    assert plan.candidate_id == candidate2.id
    assert plan.clip_id == clip2.id
    assert plan.clip_index == 2

    # Still only preflight.
    assert candidate2.status is CandidateStatus.REVIEW_PENDING
    assert clip2.status is ClipStatus.REVIEW_PENDING
    assert clip2.canonical_candidate_id is None


def test_video_only_reset_candidate_approves_against_restricted_source(
    session: Session,
) -> None:
    """F15-G2 Q7/Q8: a Clip 2 candidate legitimately generated via
    SILENT_VIDEO_ONLY_CONTEXT against a restricted Clip 1 source must
    approve successfully -- it never touched the forbidden raw audio, only
    the previous approved VIDEO. Approval must not blindly assume a
    latent continuation was requested."""
    project = Project(name="Restricted OK", slug="restricted-source-video-only-ok")
    episode, clip1, _approved1 = _restricted_source_clip1(project)

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.REVIEW_PENDING,
        previous_canonical_clip=clip1,
    )
    candidate2 = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="video/clip2.mp4",
        latent_path="h3/clip2.safetensors",
        production_contract_snapshot_json={
            "scope": {"silent_context_profile": "SILENT_VIDEO_ONLY_CONTEXT"}
        },
    )

    session.add(project)
    session.flush()

    plan = prepare_candidate_approval(session, candidate2.id)

    assert plan.candidate_id == candidate2.id
    assert clip2.canonical_candidate_id is None  # still preflight-only


def test_latent_continuation_candidate_rejected_against_restricted_source(
    session: Session,
) -> None:
    """The safety invariant this restriction exists for must still hold:
    a candidate that did NOT use SILENT_VIDEO_ONLY_CONTEXT (i.e. would
    have consumed the restricted source's forbidden raw-audio latent)
    must still fail closed."""
    project = Project(name="Restricted Blocked", slug="restricted-source-latent-blocked")
    episode, clip1, _approved1 = _restricted_source_clip1(project)

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.REVIEW_PENDING,
        previous_canonical_clip=clip1,
    )
    candidate2 = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="video/clip2.mp4",
        latent_path="h3/clip2.safetensors",
    )

    session.add(project)
    session.flush()

    with pytest.raises(CandidateApprovalError, match="RESTRICTED_CONTINUATION_SOURCE"):
        prepare_candidate_approval(session, candidate2.id)


def test_prepare_approval_prefers_delivery_artifact_over_raw_video(
    session: Session,
) -> None:
    """LF2-R4T-F15-G-P2.2 Part C: canonical promotion must copy the
    product-safe DELIVERY_VIDEO artifact when one exists for this
    Candidate, never the raw H3 video -- the same defect fixed for review
    playback (api/routes/review_media.py) applied here too."""
    _episode, _clip, candidate = _clip1_review_candidate(
        session, slug="approve-plan-delivery-preference",
    )
    candidate.artifact_set_json = {
        "delivery_video": {
            "kind": "DELIVERY_VIDEO",
            "path": "video/delivery/rendered_candidate.mp4",
            "sha256": None,
            "processing_version": "v1",
            "notes": "deterministic silent delivery",
        },
    }
    session.flush()

    plan = prepare_candidate_approval(session, candidate.id)

    assert plan.video_path == "video/delivery/rendered_candidate.mp4"
    assert plan.latent_path == "h3/rendered_candidate.safetensors", (
        "latent authority must be completely unaffected by delivery-artifact selection"
    )
