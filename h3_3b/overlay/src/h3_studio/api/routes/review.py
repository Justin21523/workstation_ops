from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session, sessionmaker

from h3_studio.core.config import resolve_runtime_first_enabled
from h3_studio.db.models import Candidate, Clip, Episode, Project, RenderJob
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    RenderJobStatus,
    RetryAction,
)
from h3_studio.production.candidate_eligibility import (
    CandidateActionEligibilityResponse,
    evaluate_candidate_action_eligibility,
)
from h3_studio.production.planning_integrity import current_planning_fingerprint
from h3_studio.story.authority_service import StoryExecutionAuthority
from h3_studio.story.runtime_budget import EpisodeRuntimeAllocator, resolve_candidate_runtime_source

router = APIRouter(prefix="/review", tags=["review"])


class ProjectSummary(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    episode_count: int
    created_at: datetime
    updated_at: datetime


class EpisodeSummary(BaseModel):
    id: uuid.UUID
    episode_number: int
    title: str
    target_runtime_sec: int
    production_status: ProductionStatus
    current_clip_id: uuid.UUID | None
    last_canonical_clip_id: uuid.UUID | None
    clip_count: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None


class ProjectDetail(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    settings: dict[str, Any]
    episodes: list[EpisodeSummary]
    created_at: datetime
    updated_at: datetime


class RenderJobSummary(BaseModel):
    id: uuid.UUID
    attempt_number: int
    status: RenderJobStatus
    backend_key: str
    external_job_id: str | None
    progress: float
    queued_at: datetime | None
    submitted_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    error_code: str | None
    error_message: str | None


class CandidateSummary(BaseModel):
    id: uuid.UUID
    candidate_number: int
    status: CandidateStatus
    parent_candidate_id: uuid.UUID | None
    retry_action: RetryAction | None
    seed: int | None
    workflow_profile_id: uuid.UUID | None
    workflow_profile_version: int | None
    video_context: int | None
    audio_context: int | None
    video_path: str | None
    canonical_video_path: str | None
    rendered_video_url: str | None
    canonical_video_url: str | None
    rejection_reason: str | None
    review_notes: str | None
    rendered_at: datetime | None
    approved_at: datetime | None
    rejected_at: datetime | None
    render_jobs: list[RenderJobSummary]


class ClipTimelineItem(BaseModel):
    id: uuid.UUID
    clip_index: int
    status: ClipStatus
    previous_canonical_clip_id: uuid.UUID | None
    canonical_candidate_id: uuid.UUID | None
    purpose: str | None
    expected_first_speaker: str | None
    expected_last_speaker: str | None
    actual_first_speaker: str | None
    actual_last_speaker: str | None
    accepted_at: datetime | None
    candidates: list[CandidateSummary]
    act_id: uuid.UUID | None = None
    scene_id: uuid.UUID | None = None
    beat_id: uuid.UUID | None = None
    act_title: str | None = None
    scene_title: str | None = None
    beat_title: str | None = None
    expected_duration_sec: float | None = None
    actual_canonical_duration_sec: float | None = None
    # LF2-R4T-F14-Q3: explicit classification of where
    # actual_canonical_duration_sec's evidence came from -- never silently
    # presented as real render evidence when it was only the pre-render
    # workflow-geometry estimate. None only when there is no canonical
    # Candidate at all yet (nothing to classify).
    runtime_source: str | None = None
    workflow_profile_key: str | None = None
    continuity_state: str = "UNVERIFIED"
    planning_state: str = "VALID"
    planning_state_reason: str | None = None


class TimelineMetrics(BaseModel):
    planned_runtime_sec: float | None
    rendered_runtime_sec: float | None
    approved_runtime_sec: float | None
    remaining_runtime_sec: float | None
    planned_clips: int
    rendered_clips: int
    accepted_clips: int
    review_pending_clips: int
    blocked_clips: int
    predicted_final_runtime_sec: float | None = None
    target_delta_sec: float | None = None
    estimated_total_clip_count: int | None = None
    remaining_clip_count: int | None = None
    allocation_version: str | None = None
    geometry_version: str | None = None
    runtime_tolerance_sec: float | None = None


class TimelineGroup(BaseModel):
    id: uuid.UUID | None
    title: str
    sequence_number: int | None
    target_runtime_sec: int | None
    children: list[dict[str, Any]]


class EpisodeTimelineResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    episode_number: int
    title: str
    target_runtime_sec: int
    production_status: ProductionStatus
    current_clip_id: uuid.UUID | None
    last_canonical_clip_id: uuid.UUID | None
    clips: list[ClipTimelineItem]
    hierarchy: list[TimelineGroup] = []
    metrics: TimelineMetrics | None = None


class CandidateDetailResponse(BaseModel):
    id: uuid.UUID
    clip_id: uuid.UUID
    candidate_number: int
    status: CandidateStatus
    parent_candidate_id: uuid.UUID | None
    retry_action: RetryAction | None
    seed: int | None
    workflow_profile_id: uuid.UUID | None
    workflow_profile_version: int | None
    video_context: int | None
    audio_context: int | None
    rendered_at: datetime | None
    approved_at: datetime | None
    rejected_at: datetime | None
    rejection_reason: str | None
    review_notes: str | None
    actual_ending_state: dict[str, object]
    prompt: str | None
    clip_spec: dict[str, object]
    prompt_master_version: str | None
    workflow_snapshot: dict[str, object]
    reference_snapshot: list[object]
    manual_overrides: dict[str, object]
    quality_gate: dict[str, object]
    advanced_qc: dict[str, object]
    output_metadata: dict[str, object]
    render_jobs: list[RenderJobSummary]
    execution_snapshot: dict[str, object] = Field(default_factory=dict)
    # F8 Section 2/31: artifact provenance (raw/continuation/delivery),
    # separately identifiable so the operator never needs to guess which
    # file is which.
    artifact_set: dict[str, object] = Field(default_factory=dict)
    # F8 Section 16/31: the current scheduled dramatic unit and Beat runtime
    # budget, so the operator can see what will render next without opening
    # raw JSON.
    dramatic_unit: dict[str, object] | None = None
    beat_budgets: dict[str, object] | None = None


class CandidateCompareResponse(BaseModel):
    clip_id: uuid.UUID
    canonical_candidate_id: uuid.UUID | None
    candidates: list[CandidateDetailResponse]


class CandidateReviewCardResponse(BaseModel):
    """Single normalized review payload shared by desktop and Discord clients."""

    candidate: CandidateDetailResponse
    episode: dict[str, object]
    clip: dict[str, object]
    canonical: bool
    speaker_mapping: list[dict[str, object]]
    latent: dict[str, object]
    media: dict[str, object]
    qc: dict[str, object]
    story_progress: dict[str, object] | None = None


def _session_factory(request: Request) -> sessionmaker[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory
    return factory


def _project_summary(project: Project) -> ProjectSummary:
    return ProjectSummary(
        id=project.id,
        name=project.name,
        slug=project.slug,
        description=project.description,
        episode_count=len(project.episodes),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _episode_summary(episode: Episode) -> EpisodeSummary:
    return EpisodeSummary(
        id=episode.id,
        episode_number=episode.episode_number,
        title=episode.title,
        target_runtime_sec=episode.target_runtime_sec,
        production_status=episode.production_status,
        current_clip_id=episode.current_clip_id,
        last_canonical_clip_id=episode.last_canonical_clip_id,
        clip_count=len(episode.clips),
        created_at=episode.created_at,
        updated_at=episode.updated_at,
        archived_at=episode.archived_at,
    )


def _render_job_summary(render_job: RenderJob) -> RenderJobSummary:
    return RenderJobSummary(
        id=render_job.id,
        attempt_number=render_job.attempt_number,
        status=render_job.status,
        backend_key=render_job.backend_key,
        external_job_id=render_job.external_job_id,
        progress=render_job.progress,
        queued_at=render_job.queued_at,
        submitted_at=render_job.submitted_at,
        started_at=render_job.started_at,
        completed_at=render_job.completed_at,
        error_code=render_job.error_code,
        error_message=render_job.error_message,
    )


def _candidate_summary(candidate: Candidate) -> CandidateSummary:
    return CandidateSummary(
        id=candidate.id,
        candidate_number=candidate.candidate_number,
        status=candidate.status,
        parent_candidate_id=candidate.parent_candidate_id,
        retry_action=candidate.retry_action,
        seed=candidate.seed,
        workflow_profile_id=candidate.workflow_profile_id,
        workflow_profile_version=candidate.workflow_profile_version,
        video_context=candidate.video_context,
        audio_context=candidate.audio_context,
        video_path=candidate.video_path,
        canonical_video_path=candidate.canonical_video_path,
        rendered_video_url=(
            f"/api/v1/review/candidates/{candidate.id}/video?variant=rendered"
            if candidate.video_path
            else None
        ),
        canonical_video_url=(
            f"/api/v1/review/candidates/{candidate.id}/video?variant=canonical"
            if candidate.canonical_video_path
            else None
        ),
        rejection_reason=candidate.rejection_reason,
        review_notes=candidate.review_notes,
        actual_ending_state=dict(candidate.clip.actual_ending_state_json or {}),
        rendered_at=candidate.rendered_at,
        approved_at=candidate.approved_at,
        rejected_at=candidate.rejected_at,
        render_jobs=[
            _render_job_summary(render_job)
            for render_job in sorted(
                candidate.render_jobs,
                key=lambda item: item.attempt_number,
            )
        ],
    )


def _clip_timeline_item(clip: Clip) -> ClipTimelineItem:
    canonical = clip.canonical_candidate
    metadata = canonical.output_metadata_json if canonical else {}
    runtime_source = resolve_candidate_runtime_source(canonical) if canonical else None
    clip_spec = getattr(clip, "clip_spec_json", {})
    expected = clip_spec.get("duration_sec") if clip_spec else None
    video_artifact = metadata.get("video_artifact") if isinstance(metadata, dict) else None
    video_metadata = video_artifact.get("metadata") if isinstance(video_artifact, dict) else None
    actual = (
        (metadata.get("media_duration_sec") if isinstance(metadata, dict) else None)
        or (video_metadata.get("duration_sec") if isinstance(video_metadata, dict) else None)
        or (metadata.get("duration_sec") if isinstance(metadata, dict) else None)
    )
    workflow_key = (
        canonical.workflow_profile.key if canonical and canonical.workflow_profile else None
    )
    planning_state = "CANONICAL" if clip.canonical_candidate_id else "UNVERIFIED"
    planning_state_reason: str | None = None
    if not clip.canonical_candidate_id:
        parents = tuple(item for item in (clip.act, clip.scene, clip.beat) if item is not None)
        archived_parent = next((item for item in parents if item.archived_at is not None), None)
        if archived_parent is not None:
            planning_state = "BLOCKED"
            planning_state_reason = "A parent story node is archived."
        elif clip.planning_snapshot_json is None or clip.planning_fingerprint is None:
            planning_state_reason = (
                "Created before planning snapshots were enabled; replan to verify inputs."
            )
        else:
            planning_state = "VALID"
            if clip.beat is not None and clip.planning_fingerprint != current_planning_fingerprint(
                clip.episode, clip.beat
            ):
                planning_state = "STALE"
                planning_state_reason = (
                    "Episode, Project, or Story inputs changed after this Clip was planned."
                )
            elif any(
                item.updated_at is not None
                and clip.updated_at is not None
                and item.updated_at > clip.updated_at
                for item in parents
            ):
                planning_state = "STALE"
                planning_state_reason = "Story structure changed after this Clip was planned."
    return ClipTimelineItem(
        id=clip.id,
        clip_index=clip.clip_index,
        status=clip.status,
        previous_canonical_clip_id=clip.previous_canonical_clip_id,
        canonical_candidate_id=clip.canonical_candidate_id,
        purpose=clip.purpose,
        expected_first_speaker=clip.expected_first_speaker,
        expected_last_speaker=clip.expected_last_speaker,
        actual_first_speaker=clip.actual_first_speaker,
        actual_last_speaker=clip.actual_last_speaker,
        accepted_at=clip.accepted_at,
        candidates=[
            _candidate_summary(candidate)
            for candidate in sorted(
                clip.candidates,
                key=lambda item: item.candidate_number,
            )
        ],
        act_id=clip.act_id,
        scene_id=clip.scene_id,
        beat_id=clip.beat_id,
        act_title=clip.act.title if clip.act else None,
        scene_title=clip.scene.title if clip.scene else None,
        beat_title=clip.beat.title if clip.beat else None,
        expected_duration_sec=float(expected) if isinstance(expected, (int, float)) else None,
        actual_canonical_duration_sec=float(actual) if isinstance(actual, (int, float)) else None,
        runtime_source=runtime_source,
        workflow_profile_key=workflow_key,
        continuity_state=("CANONICAL" if clip.canonical_candidate_id else "PENDING"),
        planning_state=planning_state,
        planning_state_reason=planning_state_reason,
    )


def _timeline_hierarchy(
    episode: Episode,
    clips: list[ClipTimelineItem],
    allocation: dict[str, Any] | None = None,
    *,
    runtime_first_enabled: bool,
) -> list[TimelineGroup]:
    # Group clips by beat_id for fast lookup
    clips_by_beat: dict[uuid.UUID, list[ClipTimelineItem]] = {}
    unresolved_clips: list[ClipTimelineItem] = []

    # Pre-populate beat map from episode story structure
    all_beat_ids = {beat.id for act in episode.acts for scene in act.scenes for beat in scene.beats}

    for clip in clips:
        if clip.beat_id and clip.beat_id in all_beat_ids:
            clips_by_beat.setdefault(clip.beat_id, []).append(clip)
        else:
            unresolved_clips.append(clip)

    result: list[TimelineGroup] = []
    sorted_acts = sorted(episode.acts, key=lambda a: (a.sequence_number or 0))
    for act in sorted_acts:
        scene_children: list[dict[str, Any]] = []
        sorted_scenes = sorted(act.scenes, key=lambda s: (s.sequence_number or 0))
        for scene in sorted_scenes:
            beat_children: list[dict[str, Any]] = []
            sorted_beats = sorted(scene.beats, key=lambda b: (b.sequence_number or 0))
            for beat in sorted_beats:
                matched_clips = clips_by_beat.get(beat.id, [])
                accepted_count = sum(
                    1
                    for item in episode.clips
                    if item.status is ClipStatus.ACCEPTED and item.beat_id == beat.id
                )
                # LF2-R4T-F14-Q3: this timeline view previously always got
                # legacy behavior here regardless of the central rollback
                # flag, because `episode=` was omitted -- pass it through so
                # this view participates in the same runtime-first authority
                # as every other consumer.
                execution = StoryExecutionAuthority.beat_plan(
                    beat,
                    episode.clips,
                    session=object_session(episode),
                    episode=episode,
                    runtime_first_enabled=runtime_first_enabled,
                )
                allocated = (
                    ((allocation or {}).get("allocation") or {}).get("beats", {}).get(str(beat.id), {})
                    if allocation
                    else {}
                )
                allocated_count = int(allocated.get("allocated_clip_count", beat.target_clip_budget))
                beat_children.append(
                    {
                        "id": beat.id,
                        "title": beat.title,
                        "sequence_number": beat.sequence_number,
                        "target_clip_budget": beat.target_clip_budget,
                        "min_clip_budget": beat.min_clip_budget,
                        "max_clip_budget": beat.max_clip_budget,
                        "allocated_clip_budget": allocated_count,
                        "accepted_clip_count": accepted_count,
                        "scheduled_clip_count": allocated_count,
                        "current_dramatic_unit": execution.current_scheduled_unit,
                        "remaining_scheduled_units": list(execution.remaining_scheduled_units),
                        "required_events_satisfied": list(execution.required_events_satisfied),
                        "required_events_remaining": list(execution.required_events_remaining),
                        "exit_eligible": execution.exit_eligible,
                        "pacing_status": execution.status,
                        "pacing_codes": list(execution.codes),
                        "clips": matched_clips,
                    }
                )
            scene_children.append(
                {
                    "id": scene.id,
                    "title": scene.title,
                    "sequence_number": scene.sequence_number,
                    "target_runtime_sec": scene.target_runtime_sec,
                    "beats": beat_children,
                }
            )
        result.append(
            TimelineGroup(
                id=act.id,
                title=act.title,
                sequence_number=act.sequence_number,
                target_runtime_sec=act.target_runtime_sec,
                children=scene_children,
            )
        )

    if unresolved_clips:
        result.append(
            TimelineGroup(
                id=None,
                title="LEGACY_UNRESOLVED",
                sequence_number=999,
                target_runtime_sec=None,
                children=[
                    {
                        "id": None,
                        "title": "Unresolved Legacy Clips",
                        "sequence_number": 999,
                        "target_runtime_sec": None,
                        "beats": [
                            {
                                "id": None,
                                "title": "Unassigned Beat",
                                "sequence_number": None,
                                "target_clip_budget": None,
                                "clips": unresolved_clips,
                            }
                        ],
                    }
                ],
            )
        )
    return result


def _candidate_detail(candidate: Candidate) -> CandidateDetailResponse:
    snapshot = candidate.workflow_snapshot_json or {}
    metadata = snapshot.get("metadata", {})
    refs = metadata.get("reference_snapshot", []) if isinstance(metadata, dict) else []
    execution_snapshot = dict(candidate.execution_snapshot_json or {})
    beat_plan = execution_snapshot.get("beat_execution_plan") or {}
    dramatic_unit = (
        {
            "current": beat_plan.get("current_scheduled_unit"),
            "role": beat_plan.get("dramatic_unit"),
            "exit_intent": beat_plan.get("exit_intent"),
            "do_not_repeat_unit_ids": beat_plan.get("do_not_repeat_unit_ids"),
            "reserved_events_for_future_clips": beat_plan.get("reserved_events_for_future_clips"),
        }
        if isinstance(beat_plan, dict) and beat_plan
        else None
    )
    beat_budgets = (
        {
            "min_clip_budget": beat_plan.get("min_clip_budget"),
            "target_clip_budget": beat_plan.get("target_clip_budget"),
            "max_clip_budget": beat_plan.get("max_clip_budget"),
            "accepted_clip_count": beat_plan.get("accepted_clip_count"),
            "status": beat_plan.get("status"),
        }
        if isinstance(beat_plan, dict) and beat_plan
        else None
    )
    return CandidateDetailResponse(
        id=candidate.id,
        clip_id=candidate.clip_id,
        candidate_number=candidate.candidate_number,
        status=candidate.status,
        parent_candidate_id=candidate.parent_candidate_id,
        retry_action=candidate.retry_action,
        seed=candidate.seed,
        workflow_profile_id=candidate.workflow_profile_id,
        workflow_profile_version=candidate.workflow_profile_version,
        video_context=candidate.video_context,
        audio_context=candidate.audio_context,
        rendered_at=candidate.rendered_at,
        approved_at=candidate.approved_at,
        rejected_at=candidate.rejected_at,
        rejection_reason=candidate.rejection_reason,
        review_notes=candidate.review_notes,
        actual_ending_state=dict(candidate.clip.actual_ending_state_json or {}),
        prompt=candidate.final_prompt,
        clip_spec=dict(candidate.clip_spec_json or {}),
        prompt_master_version=candidate.prompt_master_version,
        workflow_snapshot=dict(snapshot),
        reference_snapshot=list(refs) if isinstance(refs, list) else [],
        manual_overrides=dict(candidate.manual_override_json or {}),
        quality_gate=dict(candidate.qc_review_json or {}),
        advanced_qc=dict((candidate.qc_review_json or {}).get("advanced", {})),
        output_metadata=dict(candidate.output_metadata_json or {}),
        render_jobs=[_render_job_summary(job) for job in candidate.render_jobs],
        execution_snapshot=execution_snapshot,
        artifact_set=dict(candidate.artifact_set_json or {}),
        dramatic_unit=dramatic_unit,
        beat_budgets=beat_budgets,
    )


def _review_card(candidate: Candidate) -> CandidateReviewCardResponse:
    clip = candidate.clip
    episode = clip.episode
    spec: dict[str, Any] = dict(candidate.clip_spec_json or {})
    snapshot: dict[str, Any] = dict(candidate.workflow_snapshot_json or {})
    metadata = snapshot.get("metadata", {})
    metadata = metadata if isinstance(metadata, dict) else {}
    bindings = spec.get("bindings", [])
    bindings = bindings if isinstance(bindings, list) else []
    output = dict(candidate.output_metadata_json or {})
    profile_key = (
        metadata.get("profile_key")
        or (candidate.workflow_profile.key if candidate.workflow_profile else None)
        or "Not recorded"
    )
    workflow_mode = metadata.get("workflow_mode") or (
        candidate.workflow_profile.mode.value
        if candidate.workflow_profile and candidate.workflow_profile.mode
        else "Not recorded"
    )
    continuity = metadata.get("continuity_contract", {})
    continuity = continuity if isinstance(continuity, dict) else {}
    previous_clip = clip.previous_canonical_clip
    return CandidateReviewCardResponse(
        candidate=_candidate_detail(candidate),
        episode={
            "id": episode.id,
            "episode_number": episode.episode_number,
            "title": episode.title,
        },
        clip={
            "id": clip.id,
            "scene_id": clip.scene_id,
            "clip_index": clip.clip_index,
            "status": clip.status,
            "expected_first_speaker": clip.expected_first_speaker or spec.get("first_speaker"),
            "expected_last_speaker": clip.expected_last_speaker or spec.get("last_speaker"),
            "actual_first_speaker": clip.actual_first_speaker,
            "actual_last_speaker": clip.actual_last_speaker,
            "expected_ending_state": dict(clip.expected_ending_state_json or {}),
            "actual_ending_state": dict(clip.actual_ending_state_json or {}),
            "canonical_candidate_id": clip.canonical_candidate_id,
            "previous_canonical_clip_id": clip.previous_canonical_clip_id,
        },
        canonical=clip.canonical_candidate_id == candidate.id,
        speaker_mapping=[
            {
                key: binding.get(key)
                for key in (
                    "speaker_key",
                    "character_label",
                    "audio_slot_index",
                    "picture_slot_indexes",
                )
                if key in binding
            }
            for binding in bindings
            if isinstance(binding, dict)
        ],
        latent={
            "workflow_mode": workflow_mode,
            "workflow_profile_key": profile_key,
            "workflow_set_key": metadata.get("workflow_set_key"),
            "clip_index": clip.clip_index,
            "previous_clip_index": previous_clip.clip_index if previous_clip else None,
            "previous_canonical_clip_id": continuity.get("previous_canonical_clip_id"),
            "previous_canonical_candidate_id": continuity.get(
                "previous_canonical_candidate_id"
            ),
            "load_latent_path": continuity.get("load_latent_path"),
            "load_latent_checksum": continuity.get("load_latent_checksum"),
            "save_video_target": continuity.get("save_video_target"),
            "save_latent_target": continuity.get("save_latent_target"),
            "video_context": (
                "N/A"
                if workflow_mode == "START" and candidate.video_context is None
                else candidate.video_context
                if candidate.video_context is not None
                else continuity.get("video_context")
            ),
            "audio_context": (
                "N/A"
                if workflow_mode == "START" and candidate.audio_context is None
                else candidate.audio_context
                if candidate.audio_context is not None
                else continuity.get("audio_context")
            ),
            "prompt_master_version": candidate.prompt_master_version or "Not recorded",
        },
        media={
            "rendered_video_url": (
                f"/api/v1/review/candidates/{candidate.id}/video?variant=rendered"
                if candidate.video_path
                else None
            ),
            "canonical_video_url": (
                f"/api/v1/review/candidates/{candidate.id}/video?variant=canonical"
                if candidate.canonical_video_path
                else None
            ),
            "duration_sec": (
                output.get("video_artifact", {}).get("metadata", {}).get("duration_sec")
                if isinstance(output.get("video_artifact"), dict)
                else output.get("media_duration_sec")
            ),
            "output_metadata": {
                **output,
                "width": (
                    output.get("video_artifact", {}).get("metadata", {}).get("width")
                    if isinstance(output.get("video_artifact"), dict)
                    else output.get("width")
                ),
                "height": (
                    output.get("video_artifact", {}).get("metadata", {}).get("height")
                    if isinstance(output.get("video_artifact"), dict)
                    else output.get("height")
                ),
                "fps": (
                    output.get("video_artifact", {}).get("metadata", {}).get("fps")
                    if isinstance(output.get("video_artifact"), dict)
                    else output.get("fps")
                ),
                "sample_rate": (
                    output.get("video_artifact", {}).get("metadata", {}).get("sample_rate")
                    if isinstance(output.get("video_artifact"), dict)
                    else output.get("sample_rate")
                ),
                "duration_sec": (
                    output.get("video_artifact", {}).get("metadata", {}).get("duration_sec")
                    if isinstance(output.get("video_artifact"), dict)
                    else output.get("media_duration_sec")
                ),
                "audio_codec": (
                    output.get("video_artifact", {}).get("metadata", {}).get("audio_codec")
                    if isinstance(output.get("video_artifact"), dict)
                    else output.get("audio_codec")
                ),
            },
        },
        qc=dict(candidate.qc_review_json or {}),
        story_progress={
            "act_title": clip.beat.scene.act.title if clip.beat and clip.beat.scene and clip.beat.scene.act else None,
            "scene_title": clip.beat.scene.title if clip.beat and clip.beat.scene else None,
            "beat_title": clip.beat.title if clip.beat else None,
            "completed_events_before": (
                clip.beat.progress_json.get("completed_events", [])
                if clip.beat and isinstance(clip.beat.progress_json, dict)
                else []
            ),
            "proposed_events_advanced": spec.get("beat_events_advanced", []),
            "remaining_events": (
                clip.beat.progress_json.get("required_events_remaining", clip.beat.required_events_json)
                if clip.beat and isinstance(clip.beat.progress_json, dict)
                else (clip.beat.required_events_json if clip.beat else [])
            ),
            "exit_condition_met": (
                clip.beat.progress_json.get("exit_condition_met", False)
                if clip.beat and isinstance(clip.beat.progress_json, dict)
                else False
            ),
        },
    )


@router.get("/projects", response_model=list[ProjectSummary])
def list_projects(request: Request) -> list[ProjectSummary]:
    factory = _session_factory(request)

    with factory() as session:
        projects = session.scalars(select(Project).order_by(Project.name, Project.slug)).all()

        return [_project_summary(project) for project in projects]


@router.get("/projects/{project_id}", response_model=ProjectDetail)
def get_project(
    project_id: uuid.UUID,
    request: Request,
    include_archived: bool = Query(default=False),
) -> ProjectDetail:
    factory = _session_factory(request)

    with factory() as session:
        project = session.get(Project, project_id)

        if project is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="project does not exist",
            )

        episodes = [
            _episode_summary(episode)
            for episode in sorted(
                (
                    episode
                    for episode in project.episodes
                    if include_archived or episode.archived_at is None
                ),
                key=lambda item: item.episode_number,
            )
        ]

        return ProjectDetail(
            id=project.id,
            name=project.name,
            slug=project.slug,
            description=project.description,
            settings=dict(project.settings_json or {}),
            episodes=episodes,
            created_at=project.created_at,
            updated_at=project.updated_at,
        )


@router.get(
    "/episodes/{episode_id}/timeline",
    response_model=EpisodeTimelineResponse,
)
def get_episode_timeline(
    episode_id: uuid.UUID,
    request: Request,
    status_filter: ClipStatus | None = None,
    act_id: uuid.UUID | None = None,
    scene_id: uuid.UUID | None = None,
    beat_id: uuid.UUID | None = None,
) -> EpisodeTimelineResponse:
    factory = _session_factory(request)

    with factory() as session:
        episode = session.get(Episode, episode_id)

        if episode is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="episode does not exist",
            )

        all_clips = [
            _clip_timeline_item(clip)
            for clip in sorted(
                episode.clips,
                key=lambda item: item.clip_index,
            )
        ]

        clips = [
            clip
            for clip in all_clips
            if (status_filter is None or clip.status is status_filter)
            and (act_id is None or clip.act_id == act_id)
            and (scene_id is None or clip.scene_id == scene_id)
            and (beat_id is None or clip.beat_id == beat_id)
        ]
        expected_values = [
            item.expected_duration_sec for item in clips if item.expected_duration_sec is not None
        ]
        actual_values = [
            item.actual_canonical_duration_sec
            for item in clips
            if item.actual_canonical_duration_sec is not None
        ]
        approved = [item for item in all_clips if item.canonical_candidate_id is not None]
        accepted_runtime = sum(item.actual_canonical_duration_sec or 0 for item in approved)
        allocation: dict[str, Any] = {}
        if any(act.scenes for act in episode.acts):
            geometry = dict((episode.settings_json or {}).get("runtime_geometry") or {})
            start_duration = (
                approved[0].actual_canonical_duration_sec
                if approved and approved[0].actual_canonical_duration_sec
                else float(geometry.get("start_effective_duration_sec", 5.166667))
            )
            continuation = next(
                (item.actual_canonical_duration_sec for item in approved[1:] if item.actual_canonical_duration_sec),
                float(geometry.get("continuation_effective_duration_sec", 4.25)),
            )
            try:
                allocation = EpisodeRuntimeAllocator().allocate(
                    episode,
                    start_effective_duration_sec=float(start_duration),
                    continuation_effective_duration_sec=float(continuation),
                    accepted_effective_runtime_sec=accepted_runtime,
                )
            except ValueError:
                allocation = {}
        planned_runtime = allocation.get("predicted_final_runtime_sec")
        planned_clips = allocation.get("estimated_total_clip_count")
        metrics = TimelineMetrics(
            planned_runtime_sec=planned_runtime if planned_runtime is not None else (sum(expected_values) if expected_values else None),
            rendered_runtime_sec=sum(actual_values) if actual_values else None,
            approved_runtime_sec=accepted_runtime
            if approved
            else 0,
            remaining_runtime_sec=(
                max(
                    episode.target_runtime_sec
                    - accepted_runtime,
                    0,
                )
                if approved
                else max(float(episode.target_runtime_sec), 0)
            ),
            planned_clips=int(planned_clips) if planned_clips is not None else len(clips),
            rendered_clips=sum(
                1 for item in clips if item.actual_canonical_duration_sec is not None
            ),
            accepted_clips=sum(1 for item in clips if item.status is ClipStatus.ACCEPTED),
            review_pending_clips=sum(
                1 for item in clips if item.status is ClipStatus.REVIEW_PENDING
            ),
            blocked_clips=sum(1 for item in clips if item.status is ClipStatus.BLOCKED),
            predicted_final_runtime_sec=planned_runtime,
            target_delta_sec=allocation.get("delta_from_target_sec"),
            estimated_total_clip_count=planned_clips,
            remaining_clip_count=allocation.get("remaining_clip_count"),
            allocation_version=allocation.get("allocation_version"),
            geometry_version=allocation.get("geometry_version"),
            runtime_tolerance_sec=allocation.get("runtime_tolerance_sec"),
        )

        return EpisodeTimelineResponse(
            id=episode.id,
            project_id=episode.project_id,
            episode_number=episode.episode_number,
            title=episode.title,
            target_runtime_sec=episode.target_runtime_sec,
            production_status=episode.production_status,
            current_clip_id=episode.current_clip_id,
            last_canonical_clip_id=episode.last_canonical_clip_id,
            clips=clips,
            hierarchy=_timeline_hierarchy(
                episode,
                clips,
                allocation,
                runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
            ),
            metrics=metrics,
        )


@router.get("/candidates/{candidate_id}/detail", response_model=CandidateDetailResponse)
def get_candidate_detail(candidate_id: uuid.UUID, request: Request) -> CandidateDetailResponse:
    with _session_factory(request)() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="candidate does not exist",
            )
        return _candidate_detail(candidate)


@router.get("/candidates/{candidate_id}/review-card", response_model=CandidateReviewCardResponse)
def get_candidate_review_card(
    candidate_id: uuid.UUID, request: Request
) -> CandidateReviewCardResponse:
    with _session_factory(request)() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="candidate does not exist",
            )
        return _review_card(candidate)


@router.get("/clips/{clip_id}/compare", response_model=CandidateCompareResponse)
def compare_clip_candidates(clip_id: uuid.UUID, request: Request) -> CandidateCompareResponse:
    with _session_factory(request)() as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="clip does not exist")
        return CandidateCompareResponse(
            clip_id=clip.id,
            canonical_candidate_id=clip.canonical_candidate_id,
            candidates=[
                _candidate_detail(item)
                for item in sorted(clip.candidates, key=lambda item: item.candidate_number)
            ],
        )


@router.get(
    "/candidates/{candidate_id}/eligibility",
    response_model=CandidateActionEligibilityResponse,
)
def get_candidate_action_eligibility(
    candidate_id: uuid.UUID, request: Request
) -> CandidateActionEligibilityResponse:
    with _session_factory(request)() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="candidate does not exist",
            )
        return evaluate_candidate_action_eligibility(candidate)
