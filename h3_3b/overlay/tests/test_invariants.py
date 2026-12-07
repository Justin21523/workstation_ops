from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.domain.invariants import (
    LATENT_CONTINUATION_REQUIREMENTS,
    VIDEO_ONLY_CONTINUATION_REQUIREMENTS,
    ContinuationArtifact,
    ContinuationSourceRequirements,
    DomainInvariantError,
    continuation_source_requirements_for_profile,
    resolve_continuation_source,
    validate_continuation_source,
)


def make_chain(session: Session) -> tuple[Clip, Candidate, Candidate, Clip]:
    project = Project(name="Canonical Test", slug="canonical-test")
    episode = Episode(project=project, episode_number=1, title="Canonical Episode")
    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
    clip1_candidate = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path="latents/canonical/clip_00001.safetensors",
    )
    clip1.canonical_candidate = clip1_candidate
    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.ACCEPTED,
        previous_canonical_clip=clip1,
    )
    rejected = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REJECTED,
        latent_path="latents/candidates/clip_00002_candidate_001.safetensors",
    )
    approved = Candidate(
        clip=clip2,
        candidate_number=2,
        status=CandidateStatus.APPROVED,
        latent_path="latents/candidates/clip_00002_candidate_002.safetensors",
        canonical_latent_path="latents/canonical/clip_00002.safetensors",
    )
    clip2.canonical_candidate = approved
    clip3 = Clip(
        episode=episode,
        clip_index=3,
        status=ClipStatus.PLANNED,
        previous_canonical_clip=clip2,
    )
    session.add(project)
    session.flush()
    return clip2, rejected, approved, clip3


def test_clip_three_resolves_only_approved_clip_two_candidate(session: Session) -> None:
    _clip2, rejected, approved, clip3 = make_chain(session)

    source = resolve_continuation_source(session, clip3)

    assert source.id == approved.id
    assert source.id != rejected.id
    assert source.candidate_number == 2


def test_rejected_candidate_can_never_be_continuation_source(session: Session) -> None:
    clip2, rejected, _approved, clip3 = make_chain(session)
    clip2.canonical_candidate = rejected
    session.flush()

    with pytest.raises(DomainInvariantError, match="approved"):
        resolve_continuation_source(session, clip3)


def test_continuation_source_must_be_immediate_previous_clip(session: Session) -> None:
    _clip2, _rejected, _approved, clip3 = make_chain(session)
    clip3.clip_index = 4
    session.flush()

    with pytest.raises(DomainInvariantError, match="N-1"):
        resolve_continuation_source(session, clip3)


def test_start_clip_has_no_continuation_source(session: Session) -> None:
    project = Project(name="Start Test", slug="start-test")
    episode = Episode(project=project, episode_number=1, title="Start")
    clip1 = Clip(episode=episode, clip_index=1)
    session.add(project)
    session.flush()

    with pytest.raises(DomainInvariantError, match="START"):
        resolve_continuation_source(session, clip1)


# ---------------------------------------------------------------------------
# F15-G Audio Authority: continuation-source artifact requirements are
# mechanism-aware, not a blanket "every canonical candidate needs a latent"
# rule. validate_canonical_candidate (intrinsic canonical validity) and
# validate_continuation_source (mechanism-specific artifact suitability) are
# deliberately separate checks.
# ---------------------------------------------------------------------------


def _chain_with_candidate(
    session: Session,
    *,
    latent_path: str | None,
    canonical_latent_path: str | None,
    video_path: str | None,
    canonical_video_path: str | None,
) -> tuple[Clip, Candidate, Clip]:
    project = Project(name="Continuation Requirements Test", slug=f"cont-req-{id(session)}")
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip1 = Clip(episode=episode, clip_index=1, status=ClipStatus.ACCEPTED)
    candidate = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path=latent_path,
        canonical_latent_path=canonical_latent_path,
        video_path=video_path,
        canonical_video_path=canonical_video_path,
    )
    clip1.canonical_candidate = candidate
    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.PLANNED,
        previous_canonical_clip=clip1,
    )
    session.add(project)
    session.flush()
    return clip1, candidate, clip2


def test_continuation_source_requirements_for_profile_defaults_to_latent() -> None:
    assert (
        continuation_source_requirements_for_profile(None) == LATENT_CONTINUATION_REQUIREMENTS
    )
    assert (
        continuation_source_requirements_for_profile("SPEAKER_FIX_5CTX")
        == LATENT_CONTINUATION_REQUIREMENTS
    )


def test_continuation_source_requirements_for_profile_video_only() -> None:
    assert (
        continuation_source_requirements_for_profile("SILENT_VIDEO_ONLY_CONTEXT")
        == VIDEO_ONLY_CONTINUATION_REQUIREMENTS
    )
    assert VIDEO_ONLY_CONTINUATION_REQUIREMENTS.required_artifacts == frozenset(
        {ContinuationArtifact.VIDEO}
    )
    assert ContinuationArtifact.LATENT not in VIDEO_ONLY_CONTINUATION_REQUIREMENTS.required_artifacts


def test_normal_continue_with_valid_latent_passes(session: Session) -> None:
    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path="latents/candidates/clip_00001.safetensors",
        canonical_latent_path="latents/canonical/clip_00001.safetensors",
        video_path=None,
        canonical_video_path=None,
    )
    source = resolve_continuation_source(
        session, clip2, requirements=LATENT_CONTINUATION_REQUIREMENTS
    )
    assert source.id == candidate.id


def test_normal_continue_with_missing_latent_fails(session: Session) -> None:
    _clip1, _candidate, clip2 = _chain_with_candidate(
        session,
        latent_path=None,
        canonical_latent_path=None,
        video_path="videos/canonical/clip_00001.mp4",
        canonical_video_path="videos/canonical/clip_00001.mp4",
    )
    with pytest.raises(DomainInvariantError, match="AV latent path"):
        resolve_continuation_source(session, clip2, requirements=LATENT_CONTINUATION_REQUIREMENTS)


def test_speaker_fix_profile_with_valid_latent_passes(session: Session) -> None:
    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path="latents/candidates/clip_00001.safetensors",
        canonical_latent_path="latents/canonical/clip_00001.safetensors",
        video_path=None,
        canonical_video_path=None,
    )
    requirements = continuation_source_requirements_for_profile("SPEAKER_FIX_5CTX")
    source = resolve_continuation_source(session, clip2, requirements=requirements)
    assert source.id == candidate.id


def test_speaker_fix_profile_with_missing_latent_fails(session: Session) -> None:
    _clip1, _candidate, clip2 = _chain_with_candidate(
        session,
        latent_path=None,
        canonical_latent_path=None,
        video_path="videos/canonical/clip_00001.mp4",
        canonical_video_path="videos/canonical/clip_00001.mp4",
    )
    requirements = continuation_source_requirements_for_profile("SPEAKER_FIX_5CTX")
    with pytest.raises(DomainInvariantError, match="AV latent path"):
        resolve_continuation_source(session, clip2, requirements=requirements)


def test_video_only_context_with_valid_video_and_no_latent_passes(session: Session) -> None:
    """The core F15-G AA-2A fix: a canonical continuation source with NO
    latent (by design -- it must not carry an unsafe combined AV latent as
    continuation authority) is legitimately accepted for
    SILENT_VIDEO_ONLY_CONTEXT."""
    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path=None,
        canonical_latent_path=None,
        video_path="videos/candidates/clip_00001.mp4",
        canonical_video_path="videos/canonical/clip_00001.mp4",
    )
    requirements = continuation_source_requirements_for_profile("SILENT_VIDEO_ONLY_CONTEXT")
    source = resolve_continuation_source(session, clip2, requirements=requirements)
    assert source.id == candidate.id


def test_video_only_context_with_missing_video_fails(session: Session) -> None:
    _clip1, _candidate, clip2 = _chain_with_candidate(
        session,
        latent_path=None,
        canonical_latent_path=None,
        video_path=None,
        canonical_video_path=None,
    )
    requirements = continuation_source_requirements_for_profile("SILENT_VIDEO_ONLY_CONTEXT")
    with pytest.raises(DomainInvariantError, match="video path"):
        resolve_continuation_source(session, clip2, requirements=requirements)


def test_restricted_source_video_only_reset_allowed(session: Session) -> None:
    """F15-G2 Q7 resumption: a candidate approved *restricted* (raw audio
    continuation authority FORBIDDEN, e.g. Q7's Clip 10) remains a valid
    VIDEO_ONLY_AUDIO_RESET source -- the restriction only blocks LATENT
    requirements, never VIDEO-only ones."""
    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path="latents/candidates/clip_00001.safetensors",
        canonical_latent_path="latents/canonical/clip_00001.safetensors",
        video_path="videos/candidates/clip_00001.mp4",
        canonical_video_path="videos/canonical/clip_00001.mp4",
    )
    candidate.qc_review_json = {
        "canonical_continuation_restriction": {
            "raw_audio_continuation_authority": "FORBIDDEN",
            "required_continuation_context_strategy": "VIDEO_ONLY_AUDIO_RESET",
            "reason": "VIDEO_ONLY_AUDIO_RESET_RESTRICTED_APPROVAL",
        }
    }
    session.flush()

    video_only_requirements = continuation_source_requirements_for_profile(
        "SILENT_VIDEO_ONLY_CONTEXT"
    )
    source = resolve_continuation_source(session, clip2, requirements=video_only_requirements)
    assert source.id == candidate.id


def test_restricted_source_never_serves_latent_continuation(session: Session) -> None:
    """The same restricted candidate must fail closed for any requirement
    set that includes LATENT -- a caller must never silently reintroduce
    the unauthorized raw audio via ordinary latent continuation."""
    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path="latents/candidates/clip_00001.safetensors",
        canonical_latent_path="latents/canonical/clip_00001.safetensors",
        video_path="videos/candidates/clip_00001.mp4",
        canonical_video_path="videos/canonical/clip_00001.mp4",
    )
    candidate.qc_review_json = {
        "canonical_continuation_restriction": {
            "raw_audio_continuation_authority": "FORBIDDEN",
            "required_continuation_context_strategy": "VIDEO_ONLY_AUDIO_RESET",
            "reason": "VIDEO_ONLY_AUDIO_RESET_RESTRICTED_APPROVAL",
        }
    }
    session.flush()

    with pytest.raises(DomainInvariantError, match="RESTRICTED_CONTINUATION_SOURCE"):
        resolve_continuation_source(
            session, clip2, requirements=LATENT_CONTINUATION_REQUIREMENTS
        )


def test_video_only_context_source_validation_passes_even_if_latent_also_exists(
    session: Session,
) -> None:
    """Not-required != forbidden-to-consume: source *validation* permits a
    latent's presence (it isn't an error for one to exist), but this test
    only proves the validator's tolerance -- the actual non-consumption
    guarantee (the injector never wires it) is proven separately in
    test_workflow_injector.py / the WorkflowInjector-level SILENT_VIDEO_ONLY_CONTEXT
    tests, not here."""
    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path="latents/candidates/clip_00001.safetensors",
        canonical_latent_path="latents/canonical/clip_00001.safetensors",
        video_path="videos/candidates/clip_00001.mp4",
        canonical_video_path="videos/canonical/clip_00001.mp4",
    )
    requirements = continuation_source_requirements_for_profile("SILENT_VIDEO_ONLY_CONTEXT")
    source = resolve_continuation_source(session, clip2, requirements=requirements)
    assert source.id == candidate.id
    # The candidate legitimately still has a latent on disk -- validation
    # doesn't require its absence, it just doesn't require its presence.
    assert source.latent_path is not None


def test_rejected_candidate_fails_for_every_profile(session: Session) -> None:
    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path="latents/candidates/clip_00001.safetensors",
        canonical_latent_path="latents/canonical/clip_00001.safetensors",
        video_path="videos/canonical/clip_00001.mp4",
        canonical_video_path="videos/canonical/clip_00001.mp4",
    )
    candidate.status = CandidateStatus.REJECTED
    session.flush()
    for profile in (None, "SPEAKER_FIX_5CTX", "SILENT_VIDEO_ONLY_CONTEXT"):
        requirements = continuation_source_requirements_for_profile(profile)
        with pytest.raises(DomainInvariantError, match="approved"):
            resolve_continuation_source(session, clip2, requirements=requirements)


def test_wrong_clip_ownership_fails_validate_canonical_candidate(session: Session) -> None:
    from h3_studio.domain.invariants import validate_canonical_candidate

    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path="latents/candidates/clip_00001.safetensors",
        canonical_latent_path="latents/canonical/clip_00001.safetensors",
        video_path=None,
        canonical_video_path=None,
    )
    with pytest.raises(DomainInvariantError, match="same clip"):
        validate_canonical_candidate(clip2, candidate)


def test_same_candidate_accepted_for_video_only_but_rejected_for_normal_continue(
    session: Session,
) -> None:
    """The exact domain-semantics distinction this refactor exists to
    prove: identical source Candidate, identical requirements-resolution
    call, only the SELECTED profile differs -- and that alone changes the
    outcome. Requirements are derived from the chosen mechanism, never
    inferred from which artifacts happen to be present."""
    _clip1, candidate, clip2 = _chain_with_candidate(
        session,
        latent_path=None,
        canonical_latent_path=None,
        video_path="videos/candidates/clip_00001.mp4",
        canonical_video_path="videos/canonical/clip_00001.mp4",
    )

    video_only_requirements = continuation_source_requirements_for_profile(
        "SILENT_VIDEO_ONLY_CONTEXT"
    )
    source = resolve_continuation_source(session, clip2, requirements=video_only_requirements)
    assert source.id == candidate.id

    normal_requirements = continuation_source_requirements_for_profile(None)
    with pytest.raises(DomainInvariantError, match="AV latent path"):
        resolve_continuation_source(session, clip2, requirements=normal_requirements)


def test_validate_continuation_source_directly_both_artifacts_required() -> None:
    candidate = Candidate(
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path=None,
        canonical_latent_path=None,
        video_path="videos/candidates/clip_00001.mp4",
        canonical_video_path=None,
    )
    both_required = ContinuationSourceRequirements(
        required_artifacts=frozenset({ContinuationArtifact.VIDEO, ContinuationArtifact.LATENT})
    )
    with pytest.raises(DomainInvariantError, match="AV latent path"):
        validate_continuation_source(candidate, both_required)
