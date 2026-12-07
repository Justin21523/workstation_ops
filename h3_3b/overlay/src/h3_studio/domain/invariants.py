# backend/src/h3_studio/domain/invariants.py
from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip
from h3_studio.domain.enums import CandidateStatus, ClipStatus


class DomainInvariantError(ValueError):
    pass


def next_candidate_number(session: Session, clip_id: uuid.UUID) -> int:
    current_max = session.scalar(
        select(func.max(Candidate.candidate_number)).where(Candidate.clip_id == clip_id)
    )
    return int(current_max or 0) + 1


def validate_canonical_candidate(clip: Clip, candidate: Candidate) -> None:
    """Intrinsic canonical validity only.

    This does NOT decide whether ``candidate`` carries the artifacts a
    *future* continuation render needs -- that depends on which
    continuation mechanism the next Clip selects (normal latent CONTINUE
    vs. SILENT_VIDEO_ONLY_CONTEXT vs. ...), which is not known here and
    must never be guessed from which artifacts happen to exist. See
    ``validate_continuation_source``/``ContinuationSourceRequirements``
    for that separate, mechanism-aware check.
    """
    if candidate.clip_id != clip.id:
        raise DomainInvariantError("canonical candidate must belong to the same clip")
    if candidate.status is not CandidateStatus.APPROVED:
        raise DomainInvariantError("canonical candidate must be approved")


class ContinuationArtifact(StrEnum):
    """A source artifact a continuation mechanism may consume from the
    previous Clip's canonical Candidate."""

    VIDEO = "VIDEO"
    LATENT = "LATENT"


@dataclass(frozen=True)
class ContinuationSourceRequirements:
    """The exact set of source artifacts a selected continuation
    mechanism needs from the previous Clip's canonical Candidate.

    Requirements are derived centrally from the *selected* mechanism
    (see ``continuation_source_requirements_for_profile``) -- never from
    which artifacts happen to be present on a given Candidate. Artifact
    availability must never silently change continuation semantics.
    """

    required_artifacts: frozenset[ContinuationArtifact]


LATENT_CONTINUATION_REQUIREMENTS = ContinuationSourceRequirements(
    required_artifacts=frozenset({ContinuationArtifact.LATENT})
)
VIDEO_ONLY_CONTINUATION_REQUIREMENTS = ContinuationSourceRequirements(
    required_artifacts=frozenset({ContinuationArtifact.VIDEO})
)


def continuation_source_requirements_for_profile(
    silent_context_profile: str | None,
) -> ContinuationSourceRequirements:
    """Map a selected continuation mechanism to the source artifacts it
    actually needs.

    Normal latent CONTINUE (``silent_context_profile is None``) and the
    SPEAKER_FIX 22/5 profile both consume the previous combined AV latent
    and require it. SILENT_VIDEO_ONLY_CONTEXT deliberately never wires
    ``context_latent``/``context_audio`` (``workflows/silent_profiles.py::
    apply_video_only_context`` -- it wires the previous approved VIDEO's
    decoded frames instead) and must not require a latent; requiring one
    anyway would force fabricating or borrowing an unrelated latent just
    to pass validation, defeating the reset mechanism's purpose.
    """
    if silent_context_profile == "SILENT_VIDEO_ONLY_CONTEXT":
        return VIDEO_ONLY_CONTINUATION_REQUIREMENTS
    return LATENT_CONTINUATION_REQUIREMENTS


def validate_continuation_source(
    candidate: Candidate, requirements: ContinuationSourceRequirements
) -> None:
    """Verify ``candidate`` carries the artifacts ``requirements`` says
    the selected continuation mechanism needs.

    This is deliberately separate from ``validate_canonical_candidate``:
    a Candidate can be legitimately canonical/approved production state
    without being suitable for every possible downstream continuation
    mechanism (e.g. a video-only qualification bootstrap Candidate has no
    latent by design and is not meant to feed a normal latent CONTINUE).
    """
    if ContinuationArtifact.LATENT in requirements.required_artifacts and (
        not candidate.latent_path and not candidate.canonical_latent_path
    ):
        raise DomainInvariantError("continuation source must have an AV latent path")
    if ContinuationArtifact.VIDEO in requirements.required_artifacts and (
        not candidate.video_path and not candidate.canonical_video_path
    ):
        raise DomainInvariantError("continuation source must have a video path")


def resolve_continuation_source(
    session: Session,
    clip: Clip,
    *,
    requirements: ContinuationSourceRequirements | None = None,
) -> Candidate:
    """Resolve and validate Clip N's continuation source (Clip N-1's
    canonical Candidate).

    ``requirements`` expresses which source artifacts the *caller's*
    selected continuation mechanism actually needs (see
    ``continuation_source_requirements_for_profile``). Defaults to
    requiring a latent -- the normal, pre-existing behavior for every
    caller that does not yet pass a mechanism-specific requirement.
    """
    if clip.clip_index <= 1:
        raise DomainInvariantError("Clip 1 is a START clip and has no continuation source")
    if clip.previous_canonical_clip_id is None:
        raise DomainInvariantError("continuation clip has no explicit previous canonical clip")

    previous = session.get(Clip, clip.previous_canonical_clip_id)
    if previous is None:
        raise DomainInvariantError("previous canonical clip does not exist")
    if previous.episode_id != clip.episode_id:
        raise DomainInvariantError("previous canonical clip belongs to another episode")
    if previous.clip_index != clip.clip_index - 1:
        raise DomainInvariantError("continuation source must be Clip N-1")
    if previous.status is not ClipStatus.ACCEPTED:
        raise DomainInvariantError("previous canonical clip must be accepted")
    if previous.canonical_candidate_id is None:
        raise DomainInvariantError("previous clip has no canonical candidate")

    candidate = session.get(Candidate, previous.canonical_candidate_id)
    if candidate is None:
        raise DomainInvariantError("canonical candidate does not exist")
    validate_canonical_candidate(previous, candidate)
    resolved_requirements = requirements or LATENT_CONTINUATION_REQUIREMENTS
    validate_continuation_source(candidate, resolved_requirements)
    restriction = (candidate.qc_review_json or {}).get("canonical_continuation_restriction")
    if restriction and restriction.get("raw_audio_continuation_authority") == "FORBIDDEN":
        # F15-G2 Q7 resumption: this candidate was only ever approved
        # *restricted* -- its raw audio carries unresolved/unsafe speech and
        # was never authorized for continuation (see
        # review_command_service.py::_check_silent_canonical_safety). A
        # caller requesting LATENT artifacts here would silently reintroduce
        # that unauthorized raw audio into a new candidate's context; this
        # must fail closed regardless of which mechanism the caller thinks
        # it selected.
        required_strategy = restriction.get("required_continuation_context_strategy")
        if ContinuationArtifact.LATENT in resolved_requirements.required_artifacts:
            raise DomainInvariantError(
                f"RESTRICTED_CONTINUATION_SOURCE: this candidate's raw audio continuation "
                f"authority is FORBIDDEN; only {required_strategy} may consume it, "
                "never a latent-based continuation"
            )
    return candidate


class ContinuationContextStrategy(StrEnum):
    """The real runtime continuation mechanism selected for Clip N's
    generation -- not an audio-flavored boolean.

    LATENT_AV_CONTINUATION -- previous approved canonical LATENT required;
        ``context_latent`` wired; normal Video/Audio Context semantics.
    VIDEO_ONLY_AUDIO_RESET -- previous approved canonical VIDEO required;
        previous latent is neither required nor authorized for use;
        ``context_frames`` wired, ``context_latent``/``context_audio``
        unwired (``workflows/silent_profiles.py::apply_video_only_context``,
        empirically qualified by the AA-2A render).
    BLOCK -- no safe supported continuation path exists for this source.

    Only these three states exist. Do not add speculative untested
    mechanisms (e.g. an encoded-silence audio anchor) until they are
    themselves empirically qualified by a real render.
    """

    LATENT_AV_CONTINUATION = "LATENT_AV_CONTINUATION"
    VIDEO_ONLY_AUDIO_RESET = "VIDEO_ONLY_AUDIO_RESET"
    BLOCK = "BLOCK"


# Raw-audio classifications (from
# ``production.audio_policy.evaluate_raw_audio_epistemic``'s
# ``raw_audible_speech_technical_classification``) that must NEVER be
# treated as safe enough for ordinary combined-AV-latent continuation.
# ``SPEECH_SAFETY_UNRESOLVED``/``HUMAN_REVIEW_REQUIRED`` are the AA-1
# fail-safe outcomes (signal present, ASR inconclusive) and
# ``RECOGNIZABLE_UNEXPECTED_SPEECH`` is confident unauthorized speech --
# both are treated identically here: a later normal caller must not
# silently fall back to LATENT_AV_CONTINUATION for either.
UNSAFE_OR_UNRESOLVED_RAW_AUDIO_CLASSIFICATIONS = frozenset(
    {
        "RECOGNIZABLE_UNEXPECTED_SPEECH",
        "SPEECH_SAFETY_UNRESOLVED",
        "HUMAN_REVIEW_REQUIRED",
    }
)


def select_continuation_context_strategy(
    *,
    raw_audio_classification: str,
    video_only_reset_supported: bool,
) -> ContinuationContextStrategy:
    """Derive the safe continuation mechanism from the previous canonical
    source's real raw-audio safety evidence -- never from which artifacts
    happen to exist on the candidate, and never a Q5/Q7/project-specific
    special case.

    ``raw_audio_classification`` is the previous source's
    ``raw_audible_speech_technical_classification`` (see
    ``evaluate_raw_audio_epistemic``). ``video_only_reset_supported``
    reflects whether the current workflow/profile capability set actually
    offers ``VIDEO_ONLY_AUDIO_RESET`` (e.g. the previous source has an
    approved canonical video and the target workflow profile supports the
    reset mechanism) -- callers must derive this honestly, not assume it.

    Once a source's raw audio is classified unsafe/unresolved, this
    function structurally cannot return ``LATENT_AV_CONTINUATION`` for
    it -- that is the enforcement point preventing a later caller from
    silently reverting to ordinary latent continuation.
    """
    if raw_audio_classification not in UNSAFE_OR_UNRESOLVED_RAW_AUDIO_CLASSIFICATIONS:
        return ContinuationContextStrategy.LATENT_AV_CONTINUATION
    if video_only_reset_supported:
        return ContinuationContextStrategy.VIDEO_ONLY_AUDIO_RESET
    return ContinuationContextStrategy.BLOCK


def continuation_context_strategy_to_silent_profile(
    strategy: ContinuationContextStrategy,
) -> str | None:
    """Map the typed strategy to the existing
    ``silent_context_profile`` string ``candidate_generation.py``/
    ``workflows/injector.py`` already consume. ``BLOCK`` has no profile
    -- callers must refuse generation entirely, never submit with a
    ``None``/default fallback."""
    if strategy is ContinuationContextStrategy.VIDEO_ONLY_AUDIO_RESET:
        return "SILENT_VIDEO_ONLY_CONTEXT"
    if strategy is ContinuationContextStrategy.LATENT_AV_CONTINUATION:
        return None
    raise DomainInvariantError("BLOCK strategy has no continuation profile; refuse generation")


def continuation_source_requirements_for_strategy(
    strategy: ContinuationContextStrategy,
) -> ContinuationSourceRequirements:
    """The artifact requirements for a *resolved* strategy -- thin
    wrapper over ``continuation_source_requirements_for_profile`` so
    callers that already have a ``ContinuationContextStrategy`` (rather
    than a raw profile string) can derive requirements the same
    centralized way."""
    return continuation_source_requirements_for_profile(
        continuation_context_strategy_to_silent_profile(strategy)
    )
