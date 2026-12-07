from __future__ import annotations

import math
import subprocess
import uuid
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, StoryEvent, StoryLedgerEntry
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    SceneTransitionMode,
    StoryActorType,
    StoryEventType,
    WorkflowMode,
)
from h3_studio.domain.invariants import (
    DomainInvariantError,
    continuation_source_requirements_for_profile,
    resolve_continuation_source,
    validate_canonical_candidate,
)
from h3_studio.domain.state_machine import (
    assert_candidate_transition,
    assert_clip_transition,
)
from h3_studio.notifications import enqueue_notification
from h3_studio.production.canonical_storage import (
    CanonicalArtifact,
    CanonicalStorage,
    CanonicalStorageError,
)
from h3_studio.production.command_authority import (
    retire_superseded_production_commands_on_approval,
)
from h3_studio.production.memory_delta_approval import (
    MemoryDeltaApprovalError,
    build_actual_ending_state_enrichment,
    merge_actual_ending_state_enrichment,
    validate_and_stamp_confirmed_memory_deltas,
)
from h3_studio.production.pipeline_authority import (
    retire_superseded_pipeline_runs_on_approval,
)
from h3_studio.story.events import append_story_event
from h3_studio.story.pacing import evaluate_episode_pacing
from h3_studio.story.progress import record_approved_clip_progress
from h3_studio.story.schemas import (
    CanonicalMemoryDeltaEventPayloadV1,
    ConfirmedMemoryDeltaInput,
    StoryClockSnapshot,
    StoryEventPayload,
    StoryMemory,
)


class CandidateApprovalError(ValueError):
    """Raised when a Candidate cannot safely enter canonical approval."""


def _probe_media_duration_seconds(path: Path) -> float | None:
    """Read duration from ffprobe without allowing metadata failure to break approval."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        duration = float(result.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return duration if math.isfinite(duration) and duration > 0 else None


@dataclass(frozen=True, slots=True)
class CandidateApprovalPlan:
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    episode_id: uuid.UUID
    clip_index: int
    video_path: str
    latent_path: str


@dataclass(frozen=True, slots=True)
class VerifiedCanonicalPromotion:
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    episode_id: uuid.UUID
    clip_index: int
    video: CanonicalArtifact
    latent: CanonicalArtifact


def promote_candidate_artifacts(
    plan: CandidateApprovalPlan,
    storage: CanonicalStorage,
) -> VerifiedCanonicalPromotion:
    """
    Promote both Candidate artifacts without changing database state.

    A partial promotion is rolled back when possible. Only canonical files
    newly created by this invocation are eligible for cleanup; idempotently
    reused canonical files are preserved.
    """

    video: CanonicalArtifact | None = None

    try:
        video = storage.promote_video(
            plan.video_path,
            clip_index=plan.clip_index,
            episode_id=plan.episode_id,
        )
        latent = storage.promote_latent(
            plan.latent_path,
            clip_index=plan.clip_index,
            episode_id=plan.episode_id,
        )
    except (CanonicalStorageError, OSError) as exc:
        if video is not None:
            try:
                storage.discard_created_artifact(video)
            except (CanonicalStorageError, OSError) as cleanup_exc:
                raise CandidateApprovalError(
                    "canonical artifact promotion failed and cleanup "
                    "could not restore a clean filesystem state; "
                    f"original error: {exc}"
                ) from cleanup_exc

        raise CandidateApprovalError(f"canonical artifact promotion failed: {exc}") from exc

    return VerifiedCanonicalPromotion(
        candidate_id=plan.candidate_id,
        clip_id=plan.clip_id,
        episode_id=plan.episode_id,
        clip_index=plan.clip_index,
        video=video,
        latent=latent,
    )


def prepare_candidate_approval(
    session: Session,
    candidate_id: uuid.UUID,
) -> CandidateApprovalPlan:
    """
    Validate that a review-pending Candidate is eligible for approval.

    This function is deliberately side-effect free:
    - it does not copy/promote artifacts;
    - it does not mutate Candidate/Clip/Episode state;
    - it does not commit the session.

    Filesystem promotion and canonical DB commit are separate later steps.
    """

    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise CandidateApprovalError("candidate does not exist")

    clip = candidate.clip
    episode = clip.episode

    if candidate.status is not CandidateStatus.REVIEW_PENDING:
        raise CandidateApprovalError(
            f"candidate must be REVIEW_PENDING before approval; found {candidate.status.value}"
        )

    if clip.status is not ClipStatus.REVIEW_PENDING:
        raise CandidateApprovalError(
            f"clip must be REVIEW_PENDING before approval; found {clip.status.value}"
        )

    if clip.canonical_candidate_id is not None:
        raise CandidateApprovalError("clip already has a canonical candidate")

    if candidate.canonical_video_path is not None or candidate.canonical_latent_path is not None:
        raise CandidateApprovalError(
            "review-pending candidate must not already have canonical artifacts"
        )

    # LF2-R4T-F15-G-P2.2 Part C: canonical promotion must prefer the
    # product-safe DELIVERY_VIDEO artifact (production/delivery_pipeline.py)
    # over the raw H3 video when one exists for this Candidate -- the same
    # defect fixed for review playback (api/routes/review_media.py) applies
    # here: canonical/export storage must never inherit raw H3 audio that
    # can contain unauthorized speech. This changes only the VIDEO source;
    # latent_path below is untouched and remains the sole continuation
    # authority (DELIVERY_ARTIFACT_AFFECTS_LATENT_CONTINUATION = FALSE).
    delivery_video = (candidate.artifact_set_json or {}).get("delivery_video") or {}
    delivery_video_path = (
        delivery_video.get("path") if isinstance(delivery_video, dict) else None
    )
    video_path = (delivery_video_path or candidate.video_path or "").strip()
    if not video_path:
        raise CandidateApprovalError("candidate has no rendered video artifact path")

    latent_path = (candidate.latent_path or "").strip()
    if not latent_path:
        raise CandidateApprovalError("candidate has no rendered AV latent artifact path")

    if clip.clip_index < 1:
        raise CandidateApprovalError("clip index must be at least 1")

    if clip.clip_index == 1:
        if clip.previous_canonical_clip_id is not None:
            raise CandidateApprovalError("Clip 1 must not reference a previous canonical clip")

        if episode.last_canonical_clip_id is not None:
            raise CandidateApprovalError(
                "Clip 1 cannot be approved after the episode already has a canonical clip"
            )

    else:
        # F15-G2 Q7/Q8: the continuation-source safety check must be
        # evaluated against what THIS candidate actually consumed, not an
        # unconditional latent assumption. A candidate legitimately
        # generated via SILENT_VIDEO_ONLY_CONTEXT against a restricted
        # source (its previous canonical Clip's raw audio continuation
        # authority is FORBIDDEN) must not be rejected as if it had
        # requested a latent continuation it never used.
        own_metadata = (candidate.workflow_snapshot_json or {}).get("metadata") or {}
        wf_profile = getattr(candidate, "workflow_profile", None)
        is_start_reestablish = (
            (wf_profile is not None and wf_profile.mode is WorkflowMode.START)
            or own_metadata.get("workflow_mode") == WorkflowMode.START.value
            or own_metadata.get("scene_transition_mode") == SceneTransitionMode.NEW_SCENE_REESTABLISH.value
        )
        if not is_start_reestablish:
            own_silent_context_profile = (
                (candidate.production_contract_snapshot_json or {})
                .get("scope", {})
                .get("silent_context_profile")
            )
            own_requirements = continuation_source_requirements_for_profile(
                own_silent_context_profile
            )
            try:
                resolve_continuation_source(session, clip, requirements=own_requirements)
            except DomainInvariantError as exc:
                raise CandidateApprovalError(f"invalid continuation source: {exc}") from exc

        if episode.last_canonical_clip_id != clip.previous_canonical_clip_id:
            raise CandidateApprovalError(
                "episode last canonical clip must match this clip's "
                "explicit previous canonical clip"
            )

    return CandidateApprovalPlan(
        candidate_id=candidate.id,
        clip_id=clip.id,
        episode_id=episode.id,
        clip_index=clip.clip_index,
        video_path=video_path,
        latent_path=latent_path,
    )


@dataclass(frozen=True, slots=True)
class CandidateApprovalObservation:
    """
    Human-confirmed reality of the Candidate being approved.

    actual_ending_state is required because the next Clip must continue from
    the approved render's real ending, not merely the planned ending.
    """

    actual_ending_state: dict[str, Any]
    actual_first_speaker: str | None = None
    actual_last_speaker: str | None = None
    confirmed_completed_events: tuple[str, ...] | None = None
    exit_condition_met: bool | None = None
    confirmation_mode: str = "HUMAN_CONFIRMED_PLANNED"
    # LF2-R4T-F14-B3-2: reviewer-confirmed canonical narrative-state deltas
    # (production/memory_delta_approval.py). Optional, empty by default --
    # a Clip that establishes no durable semantic state (a silent reaction,
    # a camera-only transition, ...) approves exactly as it did before B3.
    confirmed_memory_deltas: tuple[ConfirmedMemoryDeltaInput, ...] = ()


def commit_verified_candidate_approval(
    session: Session,
    promotion: VerifiedCanonicalPromotion,
    storage: CanonicalStorage,
    *,
    observation: CandidateApprovalObservation,
) -> Candidate:
    """
    Commit one verified canonical Candidate into SQLite authority.

    Filesystem promotion occurs before this function. Immediately before
    changing database state, both canonical files are verified again.

    Repeating the exact already-committed approval is an idempotent no-op.
    """

    actual_ending_state = deepcopy(observation.actual_ending_state)
    if not actual_ending_state:
        raise CandidateApprovalError(
            "actual ending state must not be empty when approving a Candidate"
        )

    actual_first_speaker = _normalize_optional_speaker(observation.actual_first_speaker)
    actual_last_speaker = _normalize_optional_speaker(observation.actual_last_speaker)

    candidate = session.get(Candidate, promotion.candidate_id)

    protect_canonical_files = False

    try:
        if candidate is None:
            raise CandidateApprovalError("candidate does not exist")

        clip = candidate.clip
        episode = clip.episode

        if promotion.clip_id != clip.id:
            raise CandidateApprovalError("verified promotion belongs to a different clip")

        if promotion.episode_id != episode.id:
            raise CandidateApprovalError("verified promotion belongs to a different episode")

        if promotion.clip_index != clip.clip_index:
            raise CandidateApprovalError(
                "verified promotion clip index does not match the Candidate"
            )

        protect_canonical_files = (
            candidate.status is CandidateStatus.APPROVED
            or clip.status is ClipStatus.ACCEPTED
            or clip.canonical_candidate_id is not None
        )

        storage.verify_canonical_artifact(
            promotion.video,
            kind="video",
        )
        storage.verify_canonical_artifact(
            promotion.latent,
            kind="latent",
        )

        # LF2-R4T-F14-B3-2: validate and stamp confirmed_memory_deltas BEFORE
        # any canonical mutation below (candidate.status/clip.status/
        # StoryLedgerEntry are all still untouched at this point) -- any
        # failure here fails the whole approval atomically via the existing
        # try/except's session.rollback(), never a partial commit. Computed
        # here (before the idempotent-status branch) so the SAME enriched
        # actual_ending_state is used both to build a fresh StoryLedgerEntry
        # AND, on a retry of an already-approved Candidate, to compare
        # against what was already committed (see _validate_idempotent_
        # approval) -- never two different representations of the same
        # confirmed evidence.
        current_memory = StoryMemory.model_validate(
            (episode.story_projection.memory_json if episode.story_projection else {}) or {}
        )
        try:
            stamped_memory_deltas, resulting_memory = validate_and_stamp_confirmed_memory_deltas(
                observation.confirmed_memory_deltas,
                episode_id=str(episode.id),
                candidate=candidate,
                clip_id=str(clip.id),
                clip_index=clip.clip_index,
                current_memory=current_memory,
            )
        except MemoryDeltaApprovalError as exc:
            raise CandidateApprovalError(str(exc)) from exc
        if stamped_memory_deltas:
            canonical_memory_deltas = [envelope.delta for envelope in stamped_memory_deltas]
            enrichment = build_actual_ending_state_enrichment(canonical_memory_deltas, resulting_memory)
            actual_ending_state = merge_actual_ending_state_enrichment(actual_ending_state, enrichment)

        if candidate.status is CandidateStatus.APPROVED:
            _validate_idempotent_approval(
                candidate,
                promotion,
                session,
                actual_ending_state=actual_ending_state,
                actual_first_speaker=actual_first_speaker,
                actual_last_speaker=actual_last_speaker,
                stamped_memory_deltas=stamped_memory_deltas,
            )
            return candidate

        plan = prepare_candidate_approval(
            session,
            candidate.id,
        )

        if (
            plan.clip_id != promotion.clip_id
            or plan.episode_id != promotion.episode_id
            or plan.clip_index != promotion.clip_index
        ):
            raise CandidateApprovalError("verified promotion no longer matches approval preflight")

        current_video_source = storage.resolve_candidate_artifact(plan.video_path)
        current_latent_source = storage.resolve_candidate_artifact(plan.latent_path)

        if current_video_source != promotion.video.source_path:
            raise CandidateApprovalError("Candidate video source changed after canonical promotion")

        if current_latent_source != promotion.latent.source_path:
            raise CandidateApprovalError(
                "Candidate latent source changed after canonical promotion"
            )

        assert_candidate_transition(
            candidate.status,
            CandidateStatus.APPROVED,
        )
        assert_clip_transition(
            clip.status,
            ClipStatus.ACCEPTED,
        )

        approved_at = _utcnow()

        candidate.status = CandidateStatus.APPROVED
        candidate.canonical_video_path = str(promotion.video.canonical_path)
        candidate.canonical_latent_path = str(promotion.latent.canonical_path)
        candidate.approved_at = approved_at

        promotion_metadata = dict(candidate.output_metadata_json)
        promotion_metadata["canonical_promotion"] = {
            "video": {
                "path": str(promotion.video.canonical_path),
                "size_bytes": promotion.video.size_bytes,
                "sha256": promotion.video.sha256,
            },
            "latent": {
                "path": str(promotion.latent.canonical_path),
                "size_bytes": promotion.latent.size_bytes,
                "sha256": promotion.latent.sha256,
            },
        }
        candidate.output_metadata_json = promotion_metadata

        media_duration = _probe_media_duration_seconds(promotion.video.canonical_path)
        duration_source = "MEDIA_METADATA" if media_duration is not None else "WORKFLOW_ESTIMATE"
        duration_seconds = media_duration if media_duration is not None else 5.0
        promotion_metadata["media_duration_sec"] = duration_seconds
        promotion_metadata["media_duration_source"] = duration_source
        candidate.output_metadata_json = promotion_metadata

        clip.status = ClipStatus.ACCEPTED
        clip.canonical_candidate = candidate
        clip.actual_ending_state_json = actual_ending_state
        clip.actual_first_speaker = actual_first_speaker
        clip.actual_last_speaker = actual_last_speaker
        clip.accepted_at = approved_at
        record_approved_clip_progress(
            episode,
            clip,
            confirmed_events=observation.confirmed_completed_events,
            exit_condition_met=observation.exit_condition_met,
        )

        existing_ledger = session.scalar(
            select(StoryLedgerEntry).where(StoryLedgerEntry.clip_id == clip.id)
        )
        if existing_ledger is None:
            # F8 Section 15: normalized Character/Relationship/Prop/Scene
            # ledgers, built strictly from approved actual ending evidence.
            # Only human-confirmed evidence reaches here (this function runs
            # inside the approval transaction); LLM proposals never write
            # authority directly.
            from h3_studio.story.story_state_ledger import (
                build_character_ledgers_from_ending,
                build_prop_ledgers_from_ending,
                build_relationship_ledgers_from_ending,
                build_scene_temporal_ledger_from_ending,
            )

            confirmed_at_iso = approved_at.isoformat()
            normalized_ledgers = {
                "character_states": [
                    ledger.model_dump(mode="json")
                    for ledger in build_character_ledgers_from_ending(
                        episode_id=str(episode.id),
                        clip_index=clip.clip_index,
                        candidate_id=str(candidate.id),
                        actual_ending_state=actual_ending_state,
                        confirmed_at=confirmed_at_iso,
                    )
                ],
                "relationship_states": [
                    ledger.model_dump(mode="json")
                    for ledger in build_relationship_ledgers_from_ending(
                        episode_id=str(episode.id),
                        clip_index=clip.clip_index,
                        candidate_id=str(candidate.id),
                        actual_ending_state=actual_ending_state,
                        confirmed_at=confirmed_at_iso,
                    )
                ],
                "prop_states": [
                    ledger.model_dump(mode="json")
                    for ledger in build_prop_ledgers_from_ending(
                        episode_id=str(episode.id),
                        clip_index=clip.clip_index,
                        candidate_id=str(candidate.id),
                        actual_ending_state=actual_ending_state,
                        confirmed_at=confirmed_at_iso,
                    )
                ],
                "scene_temporal_state": build_scene_temporal_ledger_from_ending(
                    episode_id=str(episode.id),
                    clip_index=clip.clip_index,
                    candidate_id=str(candidate.id),
                    actual_ending_state=actual_ending_state,
                    scene_id=str(clip.beat.scene_id) if clip.beat is not None else None,
                    confirmed_at=confirmed_at_iso,
                ).model_dump(mode="json"),
            }
            session.add(
                StoryLedgerEntry(
                    episode_id=episode.id,
                    clip_id=clip.id,
                    candidate_id=candidate.id,
                    clip_index=clip.clip_index,
                    actual_ending_state_json=dict(actual_ending_state),
                    first_speaker=actual_first_speaker,
                    last_speaker=actual_last_speaker,
                    context_json={
                        "purpose": clip.purpose,
                        "expected_ending_state": dict(clip.expected_ending_state_json),
                        "workflow_profile_id": (
                            str(candidate.workflow_profile_id)
                            if candidate.workflow_profile_id
                            else None
                        ),
                        "normalized_ledgers": normalized_ledgers,
                    },
                )
            )

        episode.last_canonical_clip = clip

        validate_canonical_candidate(
            clip,
            candidate,
        )

        retire_superseded_production_commands_on_approval(
            session,
            episode=episode,
            approved_clip=clip,
            approved_candidate=candidate,
        )

        retire_superseded_pipeline_runs_on_approval(
            session,
            episode=episode,
            approved_clip=clip,
            approved_candidate=candidate,
        )

        session.flush()
        append_story_event(
            session,
            episode.id,
            StoryEventPayload(
                event_type=StoryEventType.CANDIDATE_APPROVED,
                aggregate_type="CANDIDATE",
                aggregate_id=str(candidate.id),
                actor_type=StoryActorType.HUMAN,
                idempotency_key=f"candidate-approved:{candidate.id}",
                payload={
                    "clip_id": str(clip.id),
                    "clip_index": clip.clip_index,
                    "actual_ending_state": actual_ending_state,
                },
            ),
        )
        for envelope in stamped_memory_deltas:
            # LF2-R4T-F14-B3-2: append_story_event is the SINGLE authoritative
            # path that mutates Episode.story_projection.memory_json (via
            # apply_event_to_episode_projection -> _apply_event ->
            # apply_stamped_memory_delta). resulting_memory/current_memory
            # above are used only for stamping/validation and the actual_
            # ending_state enrichment -- the real StoryMemory write happens
            # exactly once, here. The idempotency_key is backend-owned and
            # content-free (candidate_id + stable_id only), so a retry of an
            # already-committed approval (see approve_candidate's idempotent
            # branch, which returns before this loop is ever reached again)
            # can never append a duplicate event even if it somehow did.
            append_story_event(
                session,
                episode.id,
                StoryEventPayload(
                    event_type=StoryEventType.MEMORY_DELTA_CONFIRMED,
                    aggregate_type="CANDIDATE",
                    aggregate_id=str(candidate.id),
                    actor_type=StoryActorType.HUMAN,
                    idempotency_key=f"memory-delta:{candidate.id}:{envelope.stable_id}",
                    payload=envelope.model_dump(mode="json"),
                ),
            )
        previous_clock = episode.story_projection.clock_json if episode.story_projection else {}
        clock = StoryClockSnapshot.model_validate(previous_clock or {})
        clock = clock.model_copy(
            update={
                "story_elapsed_sec": clock.story_elapsed_sec + duration_seconds,
                "accepted_media_runtime_sec": clock.accepted_media_runtime_sec + duration_seconds,
                "estimated_media_runtime_sec": clock.estimated_media_runtime_sec + duration_seconds,
                "last_accepted_clip_index": clip.clip_index,
                "last_duration_source": duration_source,
                "current_act_id": str(clip.act_id) if clip.act_id else None,
                "current_scene_id": str(clip.scene_id) if clip.scene_id else None,
                "current_beat_id": str(clip.beat_id) if clip.beat_id else None,
            }
        )
        append_story_event(
            session,
            episode.id,
            StoryEventPayload(
                event_type=StoryEventType.CANONICAL_STATE_UPDATED,
                aggregate_type="EPISODE",
                aggregate_id=str(episode.id),
                actor_type=StoryActorType.SYSTEM,
                idempotency_key=f"canonical-clock:{candidate.id}",
                payload={"clock": clock.model_dump(mode="json")},
            ),
        )
        pacing = evaluate_episode_pacing(session, episode.id)
        append_story_event(
            session,
            episode.id,
            StoryEventPayload(
                event_type=StoryEventType.PACING_EVALUATED,
                aggregate_type="EPISODE",
                aggregate_id=str(episode.id),
                actor_type=StoryActorType.SYSTEM,
                idempotency_key=f"pacing:{candidate.id}",
                payload={"report": pacing.model_dump(mode="json")},
            ),
        )
        enqueue_notification(
            session,
            event_key=f"candidate-approved:{candidate.id}",
            event_type="CANDIDATE_APPROVED",
            title="Candidate approved",
            body=f"Clip {clip.clip_index}, Candidate {candidate.candidate_number} is canonical.",
            target={
                "project_id": str(clip.episode.project_id),
                "episode_id": str(clip.episode_id),
                "clip_id": str(clip.id),
                "candidate_id": str(candidate.id),
            },
            channels=("desktop", "telegram"),
        )

        session.commit()

    except CandidateApprovalError as exc:
        session.rollback()

        if not protect_canonical_files:
            _cleanup_uncommitted_promotion(
                storage,
                promotion,
                original_error=exc,
            )

        raise

    except (CanonicalStorageError, OSError) as exc:
        session.rollback()

        if not protect_canonical_files:
            _cleanup_uncommitted_promotion(
                storage,
                promotion,
                original_error=exc,
            )

        raise CandidateApprovalError(
            f"canonical approval filesystem verification failed: {exc}"
        ) from exc

    except Exception as exc:
        session.rollback()

        if not protect_canonical_files:
            _cleanup_uncommitted_promotion(
                storage,
                promotion,
                original_error=exc,
            )

        raise CandidateApprovalError(f"canonical database commit failed: {exc}") from exc

    return candidate


def _validate_idempotent_approval(
    candidate: Candidate,
    promotion: VerifiedCanonicalPromotion,
    session: Session,
    *,
    actual_ending_state: dict[str, Any],
    actual_first_speaker: str | None,
    actual_last_speaker: str | None,
    stamped_memory_deltas: list[CanonicalMemoryDeltaEventPayloadV1],
) -> None:
    clip = candidate.clip
    episode = clip.episode

    if clip.status is not ClipStatus.ACCEPTED:
        raise CandidateApprovalError("approved Candidate belongs to a Clip that is not ACCEPTED")

    if clip.canonical_candidate_id != candidate.id:
        raise CandidateApprovalError("approved Candidate is not the Clip canonical Candidate")

    if candidate.canonical_video_path != str(promotion.video.canonical_path):
        raise CandidateApprovalError(
            "approved Candidate canonical video path conflicts with this approval request"
        )

    if candidate.canonical_latent_path != str(promotion.latent.canonical_path):
        raise CandidateApprovalError(
            "approved Candidate canonical latent path conflicts with this approval request"
        )

    if candidate.approved_at is None or clip.accepted_at is None:
        raise CandidateApprovalError("canonical approval timestamps are incomplete")

    if clip.actual_ending_state_json != actual_ending_state:
        raise CandidateApprovalError(
            "Candidate is already approved with a different actual ending state"
        )

    if clip.actual_first_speaker != actual_first_speaker:
        raise CandidateApprovalError("Candidate is already approved with a different first speaker")

    if clip.actual_last_speaker != actual_last_speaker:
        raise CandidateApprovalError("Candidate is already approved with a different last speaker")

    last_canonical = episode.last_canonical_clip
    if last_canonical is None:
        raise CandidateApprovalError("approved Candidate has no Episode canonical pointer")

    if last_canonical.episode_id != episode.id or last_canonical.clip_index < clip.clip_index:
        raise CandidateApprovalError(
            "Episode canonical pointer is inconsistent with the approved Candidate"
        )

    # LF2-R4T-F14-B3-2 sec. 17/18: a retry of an already-approved Candidate
    # must never append additional MEMORY_DELTA_CONFIRMED events (this
    # function returning normally, followed by the caller's early `return
    # candidate`, already guarantees that structurally -- the event-append
    # loop is never reached again). This check additionally catches a
    # CONFLICTING retry (different confirmed_memory_deltas than what was
    # actually committed) with an explicit error, rather than silently
    # ignoring the new payload or silently rewriting canonical history.
    committed_events = session.scalars(
        select(StoryEvent)
        .where(
            StoryEvent.aggregate_type == "CANDIDATE",
            StoryEvent.aggregate_id == str(candidate.id),
            StoryEvent.event_type == StoryEventType.MEMORY_DELTA_CONFIRMED,
        )
        .order_by(StoryEvent.sequence_number)
    ).all()
    committed_payloads = [event.payload_json for event in committed_events]
    retry_payloads = [envelope.model_dump(mode="json") for envelope in stamped_memory_deltas]
    if committed_payloads != retry_payloads:
        raise CandidateApprovalError(
            "Candidate is already approved with different confirmed_memory_deltas -- "
            f"{len(committed_payloads)} canonical memory event(s) already committed, "
            f"this retry resolved to {len(retry_payloads)} differing event(s). Canonical "
            "approval evidence is immutable; submit a new Candidate/Clip revision instead "
            "of retrying with different confirmed evidence."
        )


def _cleanup_uncommitted_promotion(
    storage: CanonicalStorage,
    promotion: VerifiedCanonicalPromotion,
    *,
    original_error: Exception,
) -> None:
    cleanup_errors: list[Exception] = []

    for artifact in (
        promotion.latent,
        promotion.video,
    ):
        try:
            storage.discard_created_artifact(artifact)
        except (CanonicalStorageError, OSError) as cleanup_exc:
            cleanup_errors.append(cleanup_exc)

    if cleanup_errors:
        raise CandidateApprovalError(
            "canonical approval failed and filesystem cleanup could not "
            "restore an unambiguous state; manual recovery is required; "
            f"original error: {original_error}"
        ) from cleanup_errors[0]


def _normalize_optional_speaker(value: str | None) -> str | None:
    if value is None:
        return None

    normalized = value.strip()
    return normalized or None


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def approve_candidate(
    session: Session,
    storage: CanonicalStorage,
    candidate_id: uuid.UUID,
    *,
    observation: CandidateApprovalObservation,
) -> Candidate:
    """
    Execute the complete human-approval flow for one Candidate.

    New approval:
        preflight -> canonical pair promotion -> canonical DB commit

    Repeated approval of the already-authoritative Candidate:
        reconstruct committed promotion receipt -> verify -> idempotent commit

    The idempotent path deliberately does not require the original ComfyUI
    Candidate source files to still exist.
    """

    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise CandidateApprovalError("candidate does not exist")

    if candidate.status is CandidateStatus.APPROVED:
        promotion = _load_committed_promotion(candidate)
        return commit_verified_candidate_approval(
            session,
            promotion,
            storage,
            observation=observation,
        )

    plan = prepare_candidate_approval(
        session,
        candidate.id,
    )

    promotion = promote_candidate_artifacts(
        plan,
        storage,
    )

    return commit_verified_candidate_approval(
        session,
        promotion,
        storage,
        observation=observation,
    )


def _load_committed_promotion(
    candidate: Candidate,
) -> VerifiedCanonicalPromotion:
    """
    Reconstruct the immutable canonical receipt stored by a prior approval.

    source_path intentionally points at the canonical file here. The
    already-approved idempotent path only verifies canonical authority and
    never needs the original ComfyUI Candidate artifact.
    """

    clip = candidate.clip
    episode = clip.episode

    video_path = _required_canonical_path(
        candidate.canonical_video_path,
        label="video",
    )
    latent_path = _required_canonical_path(
        candidate.canonical_latent_path,
        label="latent",
    )

    metadata = candidate.output_metadata_json.get("canonical_promotion")
    if not isinstance(metadata, dict):
        raise CandidateApprovalError("approved Candidate has no canonical promotion metadata")

    video_metadata = metadata.get("video")
    latent_metadata = metadata.get("latent")

    video = _artifact_from_committed_metadata(
        video_path,
        video_metadata,
        label="video",
    )
    latent = _artifact_from_committed_metadata(
        latent_path,
        latent_metadata,
        label="latent",
    )

    return VerifiedCanonicalPromotion(
        candidate_id=candidate.id,
        clip_id=clip.id,
        episode_id=episode.id,
        clip_index=clip.clip_index,
        video=video,
        latent=latent,
    )


def _required_canonical_path(
    value: str | None,
    *,
    label: str,
) -> Path:
    normalized = (value or "").strip()

    if not normalized:
        raise CandidateApprovalError(f"approved Candidate has no canonical {label} path")

    return Path(normalized).expanduser().resolve()


def _artifact_from_committed_metadata(
    canonical_path: Path,
    metadata: object,
    *,
    label: str,
) -> CanonicalArtifact:
    if not isinstance(metadata, dict):
        raise CandidateApprovalError(f"approved Candidate has no canonical {label} receipt")

    stored_path = metadata.get("path")
    size_bytes = metadata.get("size_bytes")
    sha256 = metadata.get("sha256")

    if stored_path != str(canonical_path):
        raise CandidateApprovalError(
            f"approved Candidate canonical {label} receipt path conflicts with database authority"
        )

    if not isinstance(size_bytes, int) or isinstance(size_bytes, bool) or size_bytes < 0:
        raise CandidateApprovalError(
            f"approved Candidate canonical {label} receipt has invalid size"
        )

    if not isinstance(sha256, str) or len(sha256) != 64:
        raise CandidateApprovalError(
            f"approved Candidate canonical {label} receipt has invalid SHA-256"
        )

    try:
        int(sha256, 16)
    except ValueError as exc:
        raise CandidateApprovalError(
            f"approved Candidate canonical {label} receipt has invalid SHA-256"
        ) from exc

    return CanonicalArtifact(
        source_path=canonical_path,
        canonical_path=canonical_path,
        size_bytes=size_bytes,
        sha256=sha256,
        created=False,
    )
