from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    CandidateSpeechWindow,
    Clip,
    DialogueContinuationSegmentRecord,
    EpisodePromptSetting,
    ProductionCommand,
    ReferencePreset,
    RenderJob,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    AudioOutputPolicy,
    CandidateStatus,
    ClipStatus,
    RenderJobStatus,
    RetryAction,
    SceneTransitionMode,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.domain.invariants import (
    continuation_source_requirements_for_profile,
    next_candidate_number,
    resolve_continuation_source,
)
from h3_studio.domain.state_machine import (
    assert_candidate_transition,
    assert_clip_transition,
    assert_render_job_transition,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.errors import (
    ComfyUIError,
    ComfyUISubmissionRejected,
)
from h3_studio.integrations.comfyui.h3_compatibility import (
    H3_COMPATIBILITY_BLOCKS_SUBMISSION,
    check_h3_comfyui_compatibility,
)
from h3_studio.integrations.comfyui.types import (
    ComfyUIEvent,
    JobResult,
    JobState,
    OutputArtifact,
    PromptSubmission,
)
from h3_studio.notifications import enqueue_candidate_review_pending
from h3_studio.production.content_profile import build_candidate_content_profile
from h3_studio.production.reference_authority import (
    ReferenceAuthorityError,
    reference_preset_snapshot,
)
from h3_studio.production.stages import touch_command
from h3_studio.story.pacing import evaluate_episode_pacing
from h3_studio.workflows.injector import (
    InjectedWorkflow,
    ReferenceInjection,
    WorkflowInjectionRequest,
    WorkflowInjector,
)
from h3_studio.workflows.runtime_validation import validate_runtime_api_prompt


class CandidateGenerationError(ValueError):
    """Raised when a candidate cannot safely enter or continue generation."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.evidence = dict(evidence or {})

    def detail(self) -> dict[str, Any]:
        """Return safe structured diagnostics for API and durable checkpoints."""

        return {
            "error_code": self.code or "CANDIDATE_GENERATION_FAILED",
            "message": str(self),
            "evidence": dict(self.evidence),
        }


def _sha256_json(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _base_clip_spec_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Project an executable ClipSpec back to its creative contract.

    ``ExecutableClipSpec`` extends ``ClipSpec`` with backend compiler
    provenance.  The reference parity checker consumes only the creative
    contract, so passing the executable dump directly to the strict base
    schema would reject valid production plans with ``extra_forbidden``.
    Keeping this projection at the boundary also makes future compiler
    metadata safe to add without breaking candidate persistence.
    """
    from h3_studio.planning.schemas import ClipSpec

    return {
        key: value
        for key, value in payload.items()
        if key in ClipSpec.model_fields
    }


def _runtime_geometry_status(geometry: Mapping[str, Any]) -> str:
    """Return an explicit status for geometry snapshots.

    ``WorkflowRuntimeGeometry`` is a strict model and therefore does not
    carry a status field.  Treating the absence of that optional field as
    ``UNRESOLVED`` made otherwise valid production candidates fail closed at
    the final contract gate.  A snapshot is resolved only when all measured
    values required by the gate are present and positive.
    """

    explicit = geometry.get("status")
    if explicit:
        return str(explicit)
    required = (
        geometry.get("effective_new_duration_sec"),
        geometry.get("fps"),
        geometry.get("output_frames"),
    )
    return "RESOLVED" if all(float(value or 0) > 0 for value in required) else "UNRESOLVED"


@dataclass(frozen=True, slots=True)
class CandidateGenerationRequest:
    clip_id: uuid.UUID
    workflow_profile_id: uuid.UUID
    prompt: str
    seed: int
    output_prefix: str
    latent_prefix: str
    references: tuple[ReferenceInjection, ...]
    video_context: int | None = None
    audio_context: int | None = None
    ref_image_size: str | None = None
    workflow_set_key: str | None = None
    workflow_role: WorkflowRole | None = None
    reference_preset_id: uuid.UUID | None = None
    parent_candidate_id: uuid.UUID | None = None
    retry_action: RetryAction | None = None
    clip_spec_json: dict[str, Any] = field(default_factory=dict)
    prompt_master_version: str | None = None
    manual_override_json: dict[str, Any] = field(default_factory=dict)
    quality_gate_json: dict[str, Any] = field(default_factory=dict)
    reference_staging_json: dict[str, Any] = field(default_factory=dict)
    production_contract_json: dict[str, Any] = field(default_factory=dict)
    production_command_key: str | None = None
    dialogue_continuation_plan_json: dict[str, Any] | None = None
    dialogue_arc_plan_json: dict[str, Any] | None = None
    # F15-G Audio Authority: select an alternate CONTINUE context-injection
    # strategy (e.g. "SILENT_VIDEO_ONLY_CONTEXT") instead of the default
    # combined-AV-latent continuation. Real WorkflowInjector-level
    # capability (workflows/silent_profiles.py); this only threads the
    # selection + the previous-video/silence-audio sources through the
    # normal generation service so it is reachable via the same real path
    # every other Candidate uses, never a qualification-only bypass.
    silent_context_profile: str | None = None
    silence_audio_path: str | None = None
    # Server-derived typed scene authority; it controls execution geometry
    # and cannot be inferred from model-facing natural language.
    scene_transition_mode: SceneTransitionMode | None = None


@dataclass(frozen=True, slots=True)
class PreparedCandidateGeneration:
    candidate: Candidate
    render_job: RenderJob
    workflow: InjectedWorkflow


def restore_prepared_candidate_generation(
    session: Session,
    candidate_id: uuid.UUID,
) -> PreparedCandidateGeneration:
    """Restore a queued candidate and its validated runtime workflow snapshot.

    Preparation persists the exact API prompt and injector metadata before any
    external submission. Restoring that immutable snapshot makes submission a
    separate, explicit human-triggered action without rebuilding from mutable
    templates or accepting arbitrary workflow data from the client.
    """

    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise CandidateGenerationError("candidate does not exist")

    if candidate.status not in {CandidateStatus.PREPARED, CandidateStatus.QUEUED}:
        raise CandidateGenerationError("candidate is not in a renderable preparation state")

    render_job = next(
        (
            job
            for job in candidate.render_jobs
            if job.status in {RenderJobStatus.CREATED, RenderJobStatus.QUEUED}
        ),
        None,
    )
    if render_job is None:
        raise CandidateGenerationError("queued render job does not exist")

    snapshot = candidate.workflow_snapshot_json
    if not isinstance(snapshot, dict):
        raise CandidateGenerationError("candidate workflow snapshot is invalid")
    api_prompt = snapshot.get("api_prompt")
    metadata = snapshot.get("metadata")
    if not isinstance(api_prompt, dict) or not isinstance(metadata, dict):
        raise CandidateGenerationError("candidate workflow snapshot is incomplete")
    expected_api_hash = metadata.get("api_prompt_sha256")
    if expected_api_hash and str(expected_api_hash) != _sha256_json(api_prompt):
        raise CandidateGenerationError(
            "PROMPT_PARITY_FAILED: persisted ComfyUI API prompt hash does not match snapshot"
        )

    return PreparedCandidateGeneration(
        candidate=candidate,
        render_job=render_job,
        workflow=InjectedWorkflow(
            prompt=api_prompt,
            metadata=metadata,
        ),
    )


def prepare_candidate_generation(
    session: Session,
    injector: WorkflowInjector,
    request: CandidateGenerationRequest,
    *,
    object_info: Mapping[str, Any] | None = None,
    input_root: Path | None = None,
) -> PreparedCandidateGeneration:
    """
    Validate and durably stage one Candidate + RenderJob before ComfyUI submission.

    This function intentionally does not call ComfyUI. A later orchestration
    step submits the returned workflow only after the queued intent is durable.
    """

    clip = session.get(Clip, request.clip_id)
    if clip is None:
        raise CandidateGenerationError("clip does not exist")

    if clip.status is not ClipStatus.PROMPT_READY:
        raise CandidateGenerationError(
            f"clip must be PROMPT_READY before generation; found {clip.status.value}"
        )

    if request.quality_gate_json.get("plan_compile_pass") is False:
        raise CandidateGenerationError("PLAN_COMPILE_PASS_FAILED: ClipSpec did not pass plan compile")

    if request.parent_candidate_id is not None:
        parent = session.get(Candidate, request.parent_candidate_id)
        if parent is None:
            raise CandidateGenerationError("REJECT_PARENT_NOT_FOUND")
        if parent.clip_id != clip.id or parent.clip.episode.project_id != clip.episode.project_id:
            raise CandidateGenerationError(
                "SCOPE_AUTHORITY_MISMATCH: rejection parent must belong to the same Clip and Project"
            )
        if parent.status not in {CandidateStatus.REJECTED, CandidateStatus.FAILED}:
            raise CandidateGenerationError(
                "REJECT_PARENT_NOT_TERMINAL: regeneration parent must be REJECTED or FAILED"
            )

    continuation_record = None
    if request.dialogue_continuation_plan_json:
        from h3_studio.production.dialogue_continuation import (
            materialize_dialogue_continuation,
        )
        from h3_studio.production.speech_contract import DialogueSplitPlan

        beat = clip.beat
        if beat is None:
            raise CandidateGenerationError("DIALOGUE_REPLAN_REQUIRED: Clip has no Beat authority")
        plan_payload = DialogueSplitPlan.model_validate(request.dialogue_continuation_plan_json)
        beat_plan = request.quality_gate_json.get("beat_execution_plan") or {}
        continuation_record = materialize_dialogue_continuation(
            session,
            project_id=clip.episode.project_id,
            episode_id=clip.episode_id,
            beat_id=beat.id,
            dramatic_unit_id=str((beat_plan.get("current_scheduled_unit") or {}).get("unit_id") or "dialogue"),
            split_plan=plan_payload,
            accepted_clip_count=int(beat_plan.get("accepted_clip_count", 0) or 0),
            beat_max_clip_budget=int(beat.max_clip_budget),
        )
        first_segment = session.scalar(
            select(DialogueContinuationSegmentRecord).where(
                DialogueContinuationSegmentRecord.plan_id == continuation_record.id,
                DialogueContinuationSegmentRecord.segment_index == 1,
            )
        )
        if first_segment is not None:
            first_segment.clip_id = clip.id
    elif request.dialogue_arc_plan_json:
        # LF2-R4T-F14-D2: the SAME durable materialization entry point D1
        # already uses, reached here instead of the dialogue_continuation_plan_json
        # branch above only because the proactive arc-planning trigger
        # (PlanningService._attach_dialogue_arc_plan_if_valid) and D1's
        # reactive over-budget-line trigger are mutually exclusive on any
        # one proposal -- never both.
        from h3_studio.production.dialogue_arc import DialogueArcPlan
        from h3_studio.production.dialogue_continuation import materialize_dialogue_arc

        beat = clip.beat
        if beat is None:
            raise CandidateGenerationError("DIALOGUE_REPLAN_REQUIRED: Clip has no Beat authority")
        arc_payload = DialogueArcPlan.model_validate(request.dialogue_arc_plan_json)
        beat_plan = request.quality_gate_json.get("beat_execution_plan") or {}
        if arc_payload.segment_count > 1:
            continuation_record = materialize_dialogue_arc(
                session,
                project_id=clip.episode.project_id,
                episode_id=clip.episode_id,
                beat_id=beat.id,
                dramatic_unit_id=str((beat_plan.get("current_scheduled_unit") or {}).get("unit_id") or "dialogue"),
                arc_plan=arc_payload,
                accepted_clip_count=int(beat_plan.get("accepted_clip_count", 0) or 0),
                beat_max_clip_budget=int(beat.max_clip_budget),
            )
            first_segment = session.scalar(
                select(DialogueContinuationSegmentRecord).where(
                    DialogueContinuationSegmentRecord.plan_id == continuation_record.id,
                    DialogueContinuationSegmentRecord.segment_index == 1,
                )
            )
            if first_segment is not None:
                first_segment.clip_id = clip.id
        else:
            # A valid one-Clip Arc is still preserved as creative authority in
            # the Candidate snapshot; it is not a continuation obligation.
            request.quality_gate_json["single_clip_dialogue_arc"] = arc_payload.model_dump(mode="json")

    pacing = evaluate_episode_pacing(session, clip.episode_id)
    if pacing.status == "BLOCKED":
        raise CandidateGenerationError(
            "pacing watchdog blocked Candidate preparation: " + "; ".join(pacing.reasons)
        )

    active_candidate = session.scalar(
        select(Candidate)
        .where(
            Candidate.clip_id == clip.id,
            Candidate.status.in_(
                (
                    CandidateStatus.PLANNED,
                    CandidateStatus.PREPARED,
                    CandidateStatus.QUEUED,
                    CandidateStatus.GENERATING,
                    CandidateStatus.RENDERED,
                    CandidateStatus.REVIEW_PENDING,
                )
            ),
            Candidate.superseded_at.is_(None),
        )
        .order_by(Candidate.candidate_number.desc())
        .limit(1)
    )
    if request.production_command_key:
        existing_for_command = session.scalar(
            select(Candidate).where(
                Candidate.production_command_key == request.production_command_key
            )
        )
        if existing_for_command is not None:
            return restore_prepared_candidate_generation(session, existing_for_command.id)
    if active_candidate is not None:
        raise CandidateGenerationError(
            "clip already has an active candidate; resume or resolve that "
            "candidate before creating another"
        )

    profile = session.get(WorkflowProfile, request.workflow_profile_id)
    if profile is None:
        raise CandidateGenerationError("workflow profile does not exist")

    if not profile.is_active:
        raise CandidateGenerationError("workflow profile is inactive")

    if profile.project_id != clip.episode.project_id:
        raise CandidateGenerationError("workflow profile belongs to another project")

    transition_mode = request.scene_transition_mode
    if transition_mode is not None:
        if isinstance(transition_mode, str):
            try:
                transition_mode = SceneTransitionMode(transition_mode)
            except ValueError as exc:
                raise CandidateGenerationError(
                    f"invalid scene transition mode: {transition_mode}"
                ) from exc
        elif not isinstance(transition_mode, SceneTransitionMode):
            raise CandidateGenerationError(
                f"invalid scene transition mode: {transition_mode}"
            )

    if (
        request.quality_gate_json.get("prompt_profile") == "h3-timeline-first-hybrid-ref2va-v3"
        and transition_mode is None
        and clip.clip_index > 1
    ):
        raise CandidateGenerationError("SCENE_TRANSITION_AUTHORITY_MISSING")

    if clip.clip_index == 1:
        if transition_mode in {
            SceneTransitionMode.SAME_SCENE_CONTINUATION,
            SceneTransitionMode.SAME_SCENE_NEW_SHOT,
        }:
            raise CandidateGenerationError(
                "Clip 1 cannot have a continuation scene transition mode"
            )
        if request.retry_action is RetryAction.SPEAKER_FIX_5CTX:
            raise CandidateGenerationError("Speaker Fix requires a continuation clip")

    is_new_scene_reestablish = transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH
    if is_new_scene_reestablish and request.retry_action is RetryAction.SPEAKER_FIX_5CTX:
        raise CandidateGenerationError("Speaker Fix is incompatible with NEW_SCENE_REESTABLISH")

    expected_mode = (
        WorkflowMode.START
        if clip.clip_index == 1 or is_new_scene_reestablish
        else WorkflowMode.CONTINUE
    )
    if profile.mode is not expected_mode:
        raise CandidateGenerationError(
            f"clip {clip.clip_index} requires {expected_mode.value} workflow"
        )

    if request.workflow_role is not None:
        if expected_mode is WorkflowMode.START and request.workflow_role is not WorkflowRole.START:
            raise CandidateGenerationError(
                f"workflow role {request.workflow_role.value} incompatible with expected mode {expected_mode.value}"
            )
        if expected_mode is WorkflowMode.CONTINUE and request.workflow_role not in {
            WorkflowRole.CONTINUE,
            WorkflowRole.SPEAKER_FIX,
        }:
            raise CandidateGenerationError(
                f"workflow role {request.workflow_role.value} incompatible with expected mode {expected_mode.value}"
            )

    previous_canonical_latent: Path | None = None
    previous_canonical_video: Path | None = None
    previous_clip_index: int | None = None
    previous_canonical_candidate_id: uuid.UUID | None = None
    previous_canonical_latent_checksum: str | None = None
    previous_canonical_video_checksum: str | None = None
    trim_continuation: dict[str, Any] | None = None

    if clip.clip_index > 1 and not is_new_scene_reestablish:
        # F15-G Audio Authority: the previous-source artifact requirement
        # depends on the selected continuation mechanism, not a blanket
        # rule -- derived centrally via continuation_source_requirements_for_profile
        # and enforced inside resolve_continuation_source itself (domain/invariants.py),
        # so a mechanism that doesn't need a latent (SILENT_VIDEO_ONLY_CONTEXT)
        # is never forced to fabricate/borrow an unrelated one just to pass
        # validation, defeating the whole point of the audio-reset mechanism.
        continuation_requirements = continuation_source_requirements_for_profile(
            request.silent_context_profile
        )
        continuation_source = resolve_continuation_source(
            session, clip, requirements=continuation_requirements
        )
        requires_previous_latent = request.silent_context_profile != "SILENT_VIDEO_ONLY_CONTEXT"
        latent_path = continuation_source.canonical_latent_path or continuation_source.latent_path
        if requires_previous_latent:
            if latent_path is None:
                raise CandidateGenerationError("approved continuation source has no latent path")
            previous_canonical_latent = Path(latent_path)
            ep_setting = session.get(EpisodePromptSetting, clip.episode_id)
            trim_enabled = (
                ep_setting is not None
                and ep_setting.prompt_compiler == "v3"
                and bool((ep_setting.options_json or {}).get("trim_continuation", True))
            )
            if trim_enabled:
                prev_window = session.get(CandidateSpeechWindow, continuation_source.id)
                if prev_window is not None and prev_window.trim_cut_frames is not None:
                    trimmed = Path(prev_window.trim_latent_path) if prev_window.trim_latent_path else None
                    if trimmed is not None and trimmed.is_file():
                        previous_canonical_latent = trimmed
                    prev_meta = continuation_source.output_metadata_json or {}
                    trim_meta = prev_meta.get("trim_metadata") if isinstance(prev_meta, dict) else None
                    if isinstance(trim_meta, dict) and trim_meta.get("trim_cut_mp4_frames") is not None:
                        source_ctx = int(trim_meta.get("source_context_frames") or 0)
                        f_cut_mp4 = int(trim_meta["trim_cut_mp4_frames"])
                    else:
                        from h3_studio.production.latent_trim import probe_mp4_frames, read_latent_video_frames
                        prev_wf_mode = (
                            ((continuation_source.workflow_snapshot_json or {}).get("metadata") or {}).get("workflow_mode")
                        )
                        decl_ctx = 0 if str(prev_wf_mode or "").upper() == "START" else int(continuation_source.video_context or 0)
                        lat_f = read_latent_video_frames(Path(latent_path))
                        prev_vid = continuation_source.canonical_video_path or continuation_source.video_path
                        mp4_f = probe_mp4_frames(Path(prev_vid)) if prev_vid else None
                        if lat_f is not None and mp4_f is not None and (lat_f - mp4_f) >= 0:
                            source_ctx = lat_f - mp4_f
                        else:
                            source_ctx = decl_ctx
                        f_cut_mp4 = max(1, int(prev_window.trim_cut_frames) - source_ctx)
                    trim_continuation = {
                        "active": True,
                        "source_candidate_id": str(continuation_source.id),
                        "trim_cut_frames": int(prev_window.trim_cut_frames),
                        "source_context_frames": int(source_ctx),
                        "trim_cut_mp4_frames": int(f_cut_mp4),
                        "trim_latent_path": str(previous_canonical_latent),
                        "canonical_latent_path": str(latent_path),
                    }
        video_path = continuation_source.canonical_video_path or continuation_source.video_path
        if video_path is not None:
            previous_canonical_video = Path(video_path)
            if request.silent_context_profile == "SILENT_VIDEO_ONLY_CONTEXT":
                # ComfyUI's native LoadVideo node only exposes filenames
                # already present in its flat input directory -- stage the
                # approved source video there before it can be wired in.
                if input_root is None:
                    raise CandidateGenerationError(
                        "SILENT_VIDEO_ONLY_CONTEXT requires input_root to stage "
                        "the continuation context video for ComfyUI"
                    )
                from h3_studio.production.reference_staging import (
                    stage_raw_video_for_continuation_context,
                )

                previous_canonical_video = stage_raw_video_for_continuation_context(
                    previous_canonical_video, input_root=input_root
                )
        elif request.silent_context_profile == "SILENT_VIDEO_ONLY_CONTEXT":
            raise CandidateGenerationError(
                "SILENT_VIDEO_ONLY_CONTEXT requires approved continuation source video"
            )
        previous_clip_index = clip.clip_index - 1
        previous_canonical_candidate_id = continuation_source.id
        if requires_previous_latent and previous_canonical_latent is not None:
            if previous_canonical_latent.exists():
                previous_canonical_latent_checksum = hashlib.sha256(
                    previous_canonical_latent.read_bytes()
                ).hexdigest()
            else:
                raise CandidateGenerationError(
                    "CANONICAL_SOURCE_LOAD_FAILED: approved Clip N-1 latent is missing "
                    f"for Candidate {continuation_source.id}"
                )
        if (
            request.silent_context_profile == "SILENT_VIDEO_ONLY_CONTEXT"
            and previous_canonical_video is not None
        ):
            if previous_canonical_video.exists():
                previous_canonical_video_checksum = hashlib.sha256(
                    previous_canonical_video.read_bytes()
                ).hexdigest()
            else:
                raise CandidateGenerationError(
                    "CANONICAL_SOURCE_LOAD_FAILED: approved Clip N-1 video is missing "
                    f"for Candidate {continuation_source.id}"
                )

    candidate_number = next_candidate_number(session, clip.id)

    # Candidate output is backend-owned.  Keep each attempt isolated even when
    # an older caller supplies the same generic prefix for every attempt.
    #
    # H0D: namespace by clip.episode_id (a stable, globally-unique identity)
    # in addition to clip_index -- clip_index is only unique WITHIN one
    # Episode (see clip_index_per_episode), so two different Episodes (same
    # Project or different Projects) can both have a Clip at e.g. index 12.
    # Without the Episode identity here, their Candidate outputs would land
    # on the exact same relative path under ComfyUI's shared output root and
    # silently collide. Legacy persisted candidate.video_path/latent_path
    # values (without this namespace) remain valid: they are read back
    # verbatim from the DB column, never reconstructed from clip_index.
    episode_namespace = clip.episode_id.hex
    candidate_output_prefix = (
        f"h3_studio/candidates/ep_{episode_namespace}/clip_{clip.clip_index:03d}"
        f"/candidate_{candidate_number:03d}"
    )
    candidate_latent_prefix = (
        f"h3_studio/latents/ep_{episode_namespace}/clip_{clip.clip_index:03d}"
        f"/candidate_{candidate_number:03d}"
    )

    v31 = request.quality_gate_json.get("v31") or None
    workflow = injector.build(
        WorkflowInjectionRequest(
            clip_frames=int(v31["frames"]) if v31 else None,
            allow_no_references=bool(v31 and v31.get("empty_scene")),
            profile_key=profile.key,
            clip_index=clip.clip_index,
            prompt=request.prompt,
            seed=request.seed,
            output_prefix=candidate_output_prefix,
            latent_prefix=candidate_latent_prefix,
            references=request.references,
            previous_canonical_latent=previous_canonical_latent,
            previous_canonical_video=previous_canonical_video,
            previous_clip_index=previous_clip_index,
            video_context=request.video_context,
            audio_context=request.audio_context,
            active_speaker_keys=tuple(
                dict.fromkeys(
                    str(item.get("speaker_key"))
                    for item in (request.clip_spec_json.get("dialogue_turns", []) or [])
                    if isinstance(item, dict) and item.get("speaker_key")
                )
            ),
            silent_context_profile=request.silent_context_profile,
            silence_audio_path=request.silence_audio_path,
            ref_image_size=request.ref_image_size,
            scene_transition_mode=transition_mode,
        )
    )

    dialogue_texts = [
        str(item.get("text", ""))
        for item in request.clip_spec_json.get("dialogue_turns", [])
        if isinstance(item, dict) and str(item.get("text", "")).strip()
    ]

    def _prompt_contains(value: Any, needle: str) -> bool:
        if isinstance(value, str):
            return needle in value
        if isinstance(value, dict):
            return any(_prompt_contains(item, needle) for item in value.values())
        if isinstance(value, list):
            return any(_prompt_contains(item, needle) for item in value)
        return False

    prompt_is_concrete = bool(
        getattr(workflow, "workflow_json", None)
        or getattr(workflow, "metadata", {}).get("output_nodes")
    )
    if prompt_is_concrete and isinstance(workflow.prompt, (dict, list, str)) and any(
        not _prompt_contains(workflow.prompt, text) for text in dialogue_texts
    ):
        raise CandidateGenerationError("PROMPT_DIALOGUE_PARITY_FAILED")

    reference_authority: dict[str, Any] = {
        "schema_version": "r4t-f4-v1",
        "valid": True,
        "errors": [],
        "picture_bindings": [],
        "audio_bindings": [],
    }
    active_speech_authority: dict[str, Any] = {
        "schema_version": "r4t-f7-voice-v1",
        "valid": True,
        "active_speakers": [],
        "active_speech_bindings": [],
        "voice_authority_slots": [],
        "errors": [],
    }
    if request.clip_spec_json.get("bindings") and workflow.prompt and prompt_is_concrete:
        try:
            from h3_studio.planning.schemas import ClipSpec
            from h3_studio.production.voice_authority import (
                build_active_speech_bindings,
                build_reference_authority_evidence,
            )

            # ``request.clip_spec_json`` is normally the immutable executable
            # projection.  It intentionally contains compiler provenance
            # fields (proposal hash, authority hash and compiler version)
            # which are not part of the creative/base ClipSpec schema.  The
            # reference parity service only needs the base creative fields;
            # validating the whole executable payload as ClipSpec made every
            # production path fail after LLM planning at candidate
            # persistence with Pydantic ``extra_forbidden`` errors.
            executable_spec = ClipSpec.model_validate(_base_clip_spec_payload(request.clip_spec_json))
            reference_authority = build_reference_authority_evidence(
                executable_spec,
                request.references,
                workflow.prompt,
                request.prompt,
            )
            active_speech_authority = build_active_speech_bindings(
                executable_spec,
                request.references,
                workflow.prompt,
                staged_references=request.reference_staging_json.get("references", []),
            )
        except (ValueError, TypeError) as exc:
            raise CandidateGenerationError(
                "reference authority evidence could not be built: " + str(exc)
            ) from exc
        if not reference_authority["valid"]:
            raise CandidateGenerationError(
                "reference authority parity failed: "
                + "; ".join(reference_authority["errors"])
            )
        if not active_speech_authority["valid"]:
            raise CandidateGenerationError(
                "VOICE_AUTHORITY_PARITY_FAILED: "
                + "; ".join(active_speech_authority["errors"])
            )

    runtime_geometry: dict[str, Any] = {}
    try:
        from h3_studio.workflows.projection import resolve_workflow_runtime_geometry

        manifest = injector.registry.get(profile.key)
        runtime_geometry = resolve_workflow_runtime_geometry(
            manifest, injector.loader
        ).model_dump(mode="json")
    except (AttributeError, ValueError):
        # Older test injectors and historical snapshots may not expose graph
        # geometry. New production preflight treats the missing evidence as a
        # blocker; preparation itself remains inspectable for compatibility.
        runtime_geometry = {"status": "UNRESOLVED"}
    if v31 and runtime_geometry.get("output_frames"):
        # r5-v3.1 Clips have their own length: every budget below uses the injected frames, not the template's.
        fps = float(runtime_geometry["fps"])
        frames = int(v31["frames"])
        context = request.video_context or int(runtime_geometry.get("video_context_frames") or 0)
        new_frames = frames - (context if runtime_geometry.get("video_context_frames") else 0)
        if runtime_geometry.get("video_context_frames"):
            runtime_geometry["video_context_frames"] = context
        runtime_geometry.update(requested_duration_sec=frames / fps, output_frames=frames,
                                effective_new_duration_sec=new_frames / fps)

    dialogue_timing_budget: dict[str, Any] = {}
    effective_duration = runtime_geometry.get("effective_new_duration_sec")
    if isinstance(effective_duration, (int, float)) and effective_duration > 0:
        dialogue_payload = request.clip_spec_json.get("dialogue_turns", [])
        if dialogue_payload:
            from h3_studio.planning.schemas import ClipSpec
            from h3_studio.production.speech_contract import build_dialogue_timing_budget

            executable_spec = ClipSpec.model_validate(
                _base_clip_spec_payload(request.clip_spec_json)
            )
            timing = build_dialogue_timing_budget(
                executable_spec, effective_new_footage_sec=float(effective_duration)
            )
            if v31 and timing.status == "BLOCK":
                # the r5-v3.1 compiler owns this budget (it already sized the Clip from the words or asked for a split)
                timing = timing.model_copy(update={"status": "WARN", "split_required": False})
            dialogue_timing_budget = timing.model_dump(mode="json")
            if timing.status == "BLOCK":
                from h3_studio.production.speech_contract import build_dialogue_split_plan

                split_hint = ""
                split_plan: dict[str, Any] | None = None
                if timing.split_required:
                    plan = build_dialogue_split_plan(
                        executable_spec,
                        effective_new_footage_sec=float(effective_duration),
                    )
                    split_plan = plan.model_dump(mode="json")
                    split_hint = (
                        "; split_required=true"
                        f"; suggested_segments={timing.suggested_segment_count}"
                        f"; suggested_word_budget={timing.suggested_word_budget}"
                        "; split_policy=continuation_segments"
                    )
                raise CandidateGenerationError(
                    "DIALOGUE_DURATION_OVER_BUDGET: "
                    f"available={timing.available_speech_sec:.3f}s "
                    f"estimated={timing.estimated_speech_sec:.3f}s"
                    f"{split_hint}",
                    code="DIALOGUE_DURATION_OVER_BUDGET",
                    evidence={
                        "dialogue_timing_budget": dialogue_timing_budget,
                        "dialogue_split_plan": split_plan,
                    },
                )
            request.quality_gate_json["dialogue_timing_budget"] = dialogue_timing_budget

    offline_validation: dict[str, Any] | None = None
    if object_info is not None and input_root is not None:
        validation = validate_runtime_api_prompt(
            workflow.prompt,
            object_info,
            input_root=input_root,
        )
        offline_validation = {
            "valid": validation.valid,
            "errors": list(validation.errors),
            "warnings": list(validation.warnings),
            "invalid_nodes": list(validation.invalid_nodes),
        }
        if not validation.valid:
            raise CandidateGenerationError(
                "offline ComfyUI prompt validation failed: " + "; ".join(validation.errors)
            )

    video_context = workflow.metadata.get("video_context")
    audio_context = workflow.metadata.get("audio_context")

    if video_context is not None and not isinstance(video_context, int):
        raise CandidateGenerationError("workflow returned invalid video_context metadata")
    if audio_context is not None and not isinstance(audio_context, int):
        raise CandidateGenerationError("workflow returned invalid audio_context metadata")
    if profile.mode is WorkflowMode.CONTINUE:
        short_switch = (video_context == 5 and audio_context == 5 and bool(request.quality_gate_json.get("v31"))
                        and request.retry_action is RetryAction.SPEAKER_FIX_5CTX)
        if video_context != 22 and not short_switch:
            raise CandidateGenerationError("CONTINUE requires video_context=22")
        is_silent_clip = not (request.clip_spec_json or {}).get("dialogue_turns")
        from h3_studio.production.audio_policy import SILENT_SAFE_AUDIO_CONTEXT

        allowed_audio_contexts = {22, 5}
        if is_silent_clip and SILENT_SAFE_AUDIO_CONTEXT is not None:
            # F8 Section 4: only proven-safe once a controlled acceptance
            # experiment sets SILENT_SAFE_AUDIO_CONTEXT. Never the default
            # for speaking Clips; never overloads SPEAKER_FIX.
            allowed_audio_contexts.add(SILENT_SAFE_AUDIO_CONTEXT)
        if audio_context not in allowed_audio_contexts:
            raise CandidateGenerationError(
                "CONTINUE requires audio_context=22, speaker-fix=5"
                + (
                    f", or silent-safe={SILENT_SAFE_AUDIO_CONTEXT}"
                    if is_silent_clip and SILENT_SAFE_AUDIO_CONTEXT is not None
                    else ""
                )
            )
        if audio_context == 5 and request.retry_action is not RetryAction.SPEAKER_FIX_5CTX:
            raise CandidateGenerationError("audio_context=5 is restricted to SPEAKER_FIX_5CTX")
        if (
            SILENT_SAFE_AUDIO_CONTEXT is not None
            and audio_context == SILENT_SAFE_AUDIO_CONTEXT
            and not is_silent_clip
        ):
            raise CandidateGenerationError(
                "SILENT_CONTINUE_SAFE audio context is restricted to SILENT Clips"
            )

    preset_snapshot: dict[str, Any] | None = None
    if request.reference_preset_id is not None:
        preset = session.get(ReferencePreset, request.reference_preset_id)
        if preset is None or preset.project_id != clip.episode.project_id:
            raise CandidateGenerationError("reference preset does not belong to project")
        if not preset.is_active or not preset.is_locked:
            raise CandidateGenerationError("reference preset must be active and locked")
        try:
            preset_snapshot = reference_preset_snapshot(session, preset)
        except ReferenceAuthorityError as exc:
            raise CandidateGenerationError(str(exc)) from exc
    elif request.parent_candidate_id is not None:
        parent = session.get(Candidate, request.parent_candidate_id)
        if parent is not None:
            parent_metadata = (parent.workflow_snapshot_json or {}).get("metadata", {})
            inherited_snapshot = parent_metadata.get("reference_preset_snapshot")
            if isinstance(inherited_snapshot, dict):
                # Retry candidates retain the parent's immutable reference
                # evidence; they never re-resolve mutable project defaults.
                preset_snapshot = inherited_snapshot

    output_nodes = workflow.metadata.get("output_nodes") or {}

    def output_prefix(kind: str) -> str | None:
        node_id = output_nodes.get(kind)
        node = workflow.prompt.get(str(node_id)) if node_id is not None else None
        inputs = node.get("inputs") if isinstance(node, dict) else None
        value = inputs.get("filename_prefix") if isinstance(inputs, dict) else None
        return value if isinstance(value, str) else None

    candidate = Candidate(
        clip=clip,
        candidate_number=candidate_number,
        status=CandidateStatus.PREPARED,
        final_prompt=request.prompt.strip(),
        seed=request.seed,
        workflow_profile=profile,
        workflow_profile_version=profile.version,
        workflow_snapshot_json={
            "api_prompt": workflow.prompt,
            "metadata": {
                **workflow.metadata,
                "offline_injector_validation": offline_validation,
                "video_output_target": output_prefix("video"),
                "latent_output_target": output_prefix("latent"),
                "prompt_sha256": hashlib.sha256(request.prompt.strip().encode("utf-8")).hexdigest(),
                "api_prompt_sha256": _sha256_json(workflow.prompt),
                "reference_snapshot": [
                    {
                        **ref.model_dump(mode="json"),
                        "staging": next(
                            (
                                item
                                for item in request.reference_staging_json.get("references", [])
                                if item.get("slot_kind") == ref.slot_kind.value
                                and item.get("slot_index") == ref.slot_index
                            ),
                            None,
                        ),
                        "character_label": next(
                            (
                                b.get("character_label")
                                for b in (
                                    request.clip_spec_json.get("bindings", [])
                                    if isinstance(request.clip_spec_json, dict)
                                    else []
                                )
                                if isinstance(b, dict)
                                and (
                                    (
                                        (
                                            ref.slot_kind.value
                                            if hasattr(ref.slot_kind, "value")
                                            else ref.slot_kind
                                        )
                                        == "PICTURE"
                                        and ref.slot_index in (b.get("picture_slot_indexes") or ())
                                    )
                                    or (
                                        (
                                            ref.slot_kind.value
                                            if hasattr(ref.slot_kind, "value")
                                            else ref.slot_kind
                                        )
                                        == "AUDIO"
                                        and ref.slot_index == b.get("audio_slot_index")
                                    )
                                )
                            ),
                            None,
                        ),
                    }
                    for ref in request.references
                ],
                "reference_preset_snapshot": preset_snapshot,
                "reference_authority": reference_authority,
                "active_speech_authority": active_speech_authority,
                "silent_execution_profile": request.quality_gate_json.get(
                    "silent_execution_profile"
                ),
                "prompt_master_version": request.prompt_master_version,
                "prompt_master_sha256": request.quality_gate_json.get("prompt_master_sha256"),
                "h3_execution_prompt": request.quality_gate_json.get("h3_execution_prompt"),
                "h3_execution_prompt_sha256": request.quality_gate_json.get(
                    "h3_execution_prompt_sha256"
                ),
                "workflow_set_key": request.workflow_set_key,
                "workflow_role": request.workflow_role.value if request.workflow_role else None,
                "workflow_profile_key": profile.key,
                "prompt_blocks": request.quality_gate_json.get("prompt_blocks"),
                "reference_staging": dict(request.reference_staging_json),
                "pacing_contract": {
                    "pacing": dict(request.quality_gate_json.get("pacing") or {}),
                    "beat_execution_plan": dict(
                        request.quality_gate_json.get("beat_execution_plan") or {}
                    ),
                    "clip_planning_envelope": dict(
                        request.quality_gate_json.get("clip_planning_envelope") or {}
                    ),
                    "episode_runtime_plan": dict(
                        request.quality_gate_json.get("episode_runtime_plan") or {}
                    ),
                },
        "runtime_geometry": runtime_geometry,
        "dialogue_continuation": {
            "plan_id": str(continuation_record.id),
            "continuation_id": continuation_record.continuation_id,
            "current_segment_index": continuation_record.current_segment_index,
            "segment_count": continuation_record.segment_count,
        } if continuation_record is not None else None,
                "continuity_contract": {
                    "role": workflow.metadata.get("workflow_mode"),
                    "profile": profile.key,
                    "previous_canonical_candidate_id": (
                        str(previous_canonical_candidate_id)
                        if previous_canonical_candidate_id is not None
                        else None
                    ),
                    "previous_canonical_clip_id": (
                        str(clip.previous_canonical_clip_id)
                        if clip.previous_canonical_clip_id is not None
                        else None
                    ),
                    "load_latent_path": str(previous_canonical_latent)
                    if previous_canonical_latent is not None
                    else None,
                    "load_latent_checksum": previous_canonical_latent_checksum,
                    "trim_continuation": trim_continuation,
                    "video_context": video_context,
                    "audio_context": audio_context,
                    "save_video_target": output_prefix("video"),
                    "save_latent_target": output_prefix("latent"),
                },
                "temporal_contract": {
                    "scene_transition_authority": (
                        transition_mode.value
                        if isinstance(transition_mode, SceneTransitionMode)
                        else transition_mode
                    ),
                    "current_temporal_state": dict(
                        request.quality_gate_json.get("temporal_authority") or {}
                    ),
                    "future_lighting_arc": dict(
                        request.quality_gate_json.get("future_lighting_arc") or {}
                    ),
                    "temporal_transition_authorized": bool(
                        request.quality_gate_json.get("temporal_transition_authorized", False)
                    ),
                },
            },
        },
        video_context=video_context,
        audio_context=audio_context,
        parent_candidate_id=request.parent_candidate_id,
        retry_action=request.retry_action,
        clip_spec_json=dict(request.clip_spec_json),
        # LF2-R4T-F13 section L: deterministic content-class telemetry,
        # computed once at prepare time (motion_class fills in later once
        # QC's frame-difference proxy runs -- see qc_jobs.complete_qc_job).
        telemetry_json={
            "content_profile": build_candidate_content_profile(
                clip_spec_json=dict(request.clip_spec_json),
                workflow_profile_id=request.workflow_profile_id,
                video_context=video_context,
                audio_context=audio_context,
                retry_action=request.retry_action,
            ).to_dict()
        },
        prompt_master_version=request.prompt_master_version,
        manual_override_json=dict(request.manual_override_json),
        qc_review_json=dict(request.quality_gate_json),
        production_command_key=request.production_command_key,
        execution_snapshot_json={
            "schema_version": "r4t-f7-execution-snapshot-v1",
            "scheduled_event_ids": list(
                (
                    (request.quality_gate_json.get("beat_execution_plan") or {})
                    .get("current_scheduled_unit")
                    or {}
                ).get("allowed_event_ids", [])
                or (request.quality_gate_json.get("beat_execution_plan") or {}).get(
                    "allowed_event_ids_this_clip", []
                )
            ),
            "llm_proposed_event_ids": list(request.clip_spec_json.get("beat_event_ids", [])),
            "human_confirmed_event_ids": [],
            "schedule_version": (request.quality_gate_json.get("beat_execution_plan") or {}).get("schedule_version"),
            "current_scheduled_unit": (request.quality_gate_json.get("beat_execution_plan") or {}).get("current_scheduled_unit"),
            "reserved_event_ids": list(
                (request.quality_gate_json.get("beat_execution_plan") or {}).get(
                    "reserved_event_ids_for_future_clips", []
                )
            ),
            "runtime_geometry": runtime_geometry,
            "dialogue_timing_budget": dialogue_timing_budget,
            "h3_execution_prompt": request.quality_gate_json.get("h3_execution_prompt"),
            "h3_execution_prompt_sha256": request.quality_gate_json.get(
                "h3_execution_prompt_sha256"
            ),
            "prompt_master_sha256": request.quality_gate_json.get("prompt_master_sha256"),
            "continuation_prompt_timeline": request.quality_gate_json.get(
                "continuation_prompt_timeline"
            ),
            "active_speech_authority": active_speech_authority,
            "v3_frozen_composition": request.quality_gate_json.get("v3_frozen_composition"),
            "dialogue_sha256": hashlib.sha256(
                "\n".join(
                    str(item.get("text", ""))
                    for item in request.clip_spec_json.get("dialogue_turns", [])
                ).encode("utf-8")
            ).hexdigest(),
            "previous_canonical_candidate_id": str(previous_canonical_candidate_id) if previous_canonical_candidate_id else None,
            "dialogue_continuation": {
                "plan_id": str(continuation_record.id),
                "continuation_id": continuation_record.continuation_id,
                "current_segment_index": continuation_record.current_segment_index,
                "segment_count": continuation_record.segment_count,
            } if continuation_record is not None else None,
        },
    )

    # LF2-R4T-F14-G-R sec.7/10: moved earlier (was previously computed only
    # after the contract check, at persistence time) so the REAL, live
    # voice-authority evidence -- not a caller-supplied/empty placeholder --
    # is available to feed `evaluate_production_contract`'s
    # `speaker_voice_authority` parameter and, through it, the
    # H3_PROMPT_SEMANTIC_COVERAGE check's REFERENCE_VOICE_ROLES obligation.
    # Computed exactly once; the same value is reused below for the existing
    # workflow-snapshot assignment -- no duplicate computation.
    from h3_studio.production.voice_authority import build_voice_authority_evidence

    live_speaker_voice_authority = build_voice_authority_evidence(
        candidate.workflow_snapshot_json["metadata"].get("reference_snapshot", []),
        workflow.prompt,
        active_speaker_keys=tuple(
            dict.fromkeys(
                str(item.get("speaker_key"))
                for item in (request.clip_spec_json.get("dialogue_turns", []) or [])
                if isinstance(item, dict) and item.get("speaker_key")
            )
        ),
    )
    candidate.workflow_snapshot_json["metadata"]["voice_authority"] = live_speaker_voice_authority

    # The adapter supplies the authority inputs and this function supplies the
    # final runtime projection.  Persist one immutable contract beside the
    # existing workflow snapshot so every consumer can inspect the exact
    # request that was allowed to render.
    #
    # T2-H0C: production contract evaluation is UNCONDITIONAL -- every real
    # Candidate-generation entry point (fresh, reroll, SPEAKER_FIX_5CTX
    # retry) reaches this block regardless of request origin, and a request
    # that never populates `production_contract_json` fails closed here
    # exactly like one with genuinely missing authority: `strict_evidence`
    # makes each check BLOCK on absent required evidence (see contract.py),
    # and `if not contract.ready_to_render: raise CandidateGenerationError`
    # below turns that into a hard failure before render. There is no
    # truthiness-based bypass left in this path.
    from h3_studio.production.contract import evaluate_production_contract, sha256_json

    contract_input = dict(request.production_contract_json)
    supplied_scope = dict(contract_input.get("scope") or {})
    supplied_scope.update(
        {
            "project_id": str(clip.episode.project_id),
            "episode_id": str(clip.episode_id),
            "clip_id": str(clip.id),
            "workflow_role": profile.mode.value,
            "silent_context_profile": request.silent_context_profile,
        }
    )
    supplied_ending = dict(contract_input.get("actual_ending_authority") or {})
    ending_state = supplied_ending.get("state")
    if isinstance(ending_state, dict) and ending_state:
        supplied_ending.setdefault("actual_ending_sha256", sha256_json(ending_state))
    contract = evaluate_production_contract(
        scope=supplied_scope,
        story_authority=dict(contract_input.get("story_authority") or {}),
        pacing_authority=dict(contract_input.get("pacing_authority") or {}),
        runtime_budget={
            **dict(contract_input.get("runtime_budget") or {}),
            "runtime_geometry": runtime_geometry,
            "runtime_geometry_status": _runtime_geometry_status(runtime_geometry),
        },
        previous_canonical_authority={
            **dict(contract_input.get("previous_canonical_authority") or {}),
            "candidate_id": str(previous_canonical_candidate_id)
            if previous_canonical_candidate_id
            else None,
            "clip_id": str(clip.previous_canonical_clip_id)
            if clip.previous_canonical_clip_id
            else None,
            "latent_path": str(previous_canonical_latent)
            if previous_canonical_latent
            else None,
            "latent_sha256": previous_canonical_latent_checksum,
            "video_path": str(previous_canonical_video)
            if previous_canonical_video
            else None,
            "video_sha256": previous_canonical_video_checksum,
            "actual_ending_sha256": supplied_ending.get("actual_ending_sha256"),
        },
        actual_ending_authority=supplied_ending,
        environment_authority=dict(contract_input.get("environment_authority") or {}),
        reference_authority=reference_authority,
        speaker_voice_authority=live_speaker_voice_authority,
        speech_contract=dict(contract_input.get("speech_contract") or {}),
        clip_spec=dict(request.clip_spec_json),
        prompt_master={
            # The runtime prompt is H3ExecutionPromptV2.  PromptMaster's
            # semantic hash is retained separately in the quality and
            # execution snapshots and must not be compared to the
            # model-facing projection byte-for-byte.
            "sha256": request.quality_gate_json.get("prompt_master_sha256")
            or request.quality_gate_json.get("prompt_sha256"),
            "execution_sha256": request.quality_gate_json.get(
                "h3_execution_prompt_sha256"
            )
            or request.quality_gate_json.get("prompt_sha256"),
            "version": request.prompt_master_version,
        },
        runtime_workflow={
            "profile": profile.key,
        "prompt_sha256": hashlib.sha256(request.prompt.strip().encode("utf-8")).hexdigest(),
        "api_prompt_sha256": _sha256_json(workflow.prompt),
            # LF2-R4T-F15-G-P2: genuine independent readback, not a
            # second hash of the same source string -- this is the
            # sha256 WorkflowInjector._verify_effective_input computed
            # by re-reading the prompt text node out of the API graph
            # that is about to be submitted (workflows/injector.py),
            # so a mismatch against compiler_h3_prompt_sha256 would
            # prove the built graph actually diverged, not just that
            # two copies of the same variable were hashed twice.
            "comfyui_effective_prompt_sha256": (
                (workflow.metadata.get("comfyui_effective_input") or {}).get(
                    "prompt_text_sha256"
                )
            ),
            "injection_valid": True,
            "injection_source": "WORKFLOW_INJECTOR",
            "runtime_geometry_status": _runtime_geometry_status(runtime_geometry),
            "runtime_geometry": runtime_geometry,
        },
        final_prompt=request.prompt,
        output_authority={
            "candidate_namespace": candidate_output_prefix,
            "latent_namespace": candidate_latent_prefix,
        },
        quality_gate=request.quality_gate_json,
        strict_evidence=True,
        selected_references=request.references,
    )
    if not contract.ready_to_render:
        from h3_studio.production.contract import contract_blockers

        # LF2-R4T-F14-G-R sec.17/18: when the H3_PROMPT_SEMANTIC_COVERAGE
        # check specifically is what blocked, surface the real,
        # machine-readable ProductionFailureCode.PROMPT_COMPILER_INVARIANT_FAILED
        # (never a new ProductionFailureCode) rather than relying on the
        # blocker reason STRING alone containing similar words -- every
        # other check's blocking behavior is completely unchanged.
        coverage_block = next(
            (item for item in contract.checks if item.key == "H3_PROMPT_SEMANTIC_COVERAGE" and item.status == "BLOCK"),
            None,
        )
        raise CandidateGenerationError(
            "production contract blocked render: " + "; ".join(contract_blockers(contract))
            + (
                "; coverage_obligations="
                + repr([
                    item.get("obligation_key")
                    for item in coverage_block.evidence.get("blocking_obligations", [])
                ])
                if coverage_block is not None
                else ""
            ),
            code="PROMPT_COMPILER_INVARIANT_FAILED" if coverage_block is not None else None,
            evidence={"h3_prompt_semantic_coverage": coverage_block.evidence} if coverage_block is not None else {},
        )
    candidate.production_contract_snapshot_json = contract.model_dump(mode="json")
    candidate.production_contract_hash = contract.sha256()

    render_job = RenderJob(
        candidate=candidate,
        attempt_number=1,
        status=RenderJobStatus.CREATED,
        backend_key=profile.backend_key,
        progress=0.0,
    )

    try:
        session.add(candidate)
        session.add(render_job)
        session.commit()
    except Exception:
        session.rollback()
        raise

    return PreparedCandidateGeneration(
        candidate=candidate,
        render_job=render_job,
        workflow=workflow,
    )


def queue_prepared_candidate_generation(
    session: Session,
    candidate_id: uuid.UUID,
) -> PreparedCandidateGeneration:
    """Authorize a prepared candidate for the render worker.

    Preparation deliberately leaves the RenderJob in CREATED.  This is the
    only transition that makes a candidate worker-consumable and records the
    explicit human render request.
    """
    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise CandidateGenerationError("candidate does not exist")
    render_job = next(
        (job for job in candidate.render_jobs if job.status is RenderJobStatus.CREATED),
        None,
    )
    if render_job is None:
        raise CandidateGenerationError("prepared render job does not exist")
    assert_candidate_transition(candidate.status, CandidateStatus.QUEUED)
    assert_render_job_transition(render_job.status, RenderJobStatus.QUEUED)
    now = _utcnow()
    candidate.status = CandidateStatus.QUEUED
    render_job.status = RenderJobStatus.QUEUED
    render_job.queued_at = now
    render_job.render_authorized_at = now
    session.commit()
    return restore_prepared_candidate_generation(session, candidate.id)


def revoke_render_authorization(
    session: Session,
    candidate_id: uuid.UUID,
) -> None:
    """Return an authorized-but-not-submitted candidate to preparation hold."""
    prepared = restore_prepared_candidate_generation(session, candidate_id)
    candidate = prepared.candidate
    job = prepared.render_job
    if candidate.status is not CandidateStatus.QUEUED or job.status is not RenderJobStatus.QUEUED:
        raise CandidateGenerationError("candidate is not awaiting render submission")
    assert_candidate_transition(candidate.status, CandidateStatus.PREPARED)
    assert_render_job_transition(job.status, RenderJobStatus.CREATED)
    candidate.status = CandidateStatus.PREPARED
    job.status = RenderJobStatus.CREATED
    job.queued_at = None
    job.render_authorized_at = None
    session.commit()


async def submit_prepared_candidate_generation(
    session: Session,
    client: ComfyUIClient,
    prepared: PreparedCandidateGeneration,
    *,
    comfyui_root: Path | None = None,
) -> PromptSubmission:
    """
    Submit one durably queued Candidate to ComfyUI exactly once.

    A deterministic client ID is committed before the external request. This
    gives later recovery logic a correlation key when submission outcome is
    uncertain because of a timeout, disconnect, or protocol failure.

    PR-5A / PR-5A.1: every real production call site passes
    ``comfyui_root=settings.resolved_h3_compatibility_root``, which is a
    real, resolved Path for every environment except "test" (where it is
    None -- the same established convention
    integrations/runtime/service.py already uses to distinguish a
    controlled test double from a real dependency). When a real Path is
    passed, ANY non-READY compatibility status fails closed -- there is no
    partially-trusted state. ``comfyui_root=None`` (the default, and what
    "test" environment resolves to) skips the check entirely -- this is a
    deliberate narrowing of WHERE the check applies, never a weakening of
    what a non-READY result means once it runs. Direct unit-test
    invocations of this function that exercise unrelated submission
    behavior are unaffected; the gate itself has its own focused tests
    that pass a real root and assert the full fail-closed policy.
    """

    if comfyui_root is not None:
        compatibility = check_h3_comfyui_compatibility(comfyui_root)
        if compatibility.status in H3_COMPATIBILITY_BLOCKS_SUBMISSION:
            raise CandidateGenerationError(
                f"H3_COMFYUI_INCOMPATIBLE:{compatibility.status}: {compatibility.reason}"
            )

    candidate = session.get(Candidate, prepared.candidate.id)
    render_job = session.get(RenderJob, prepared.render_job.id)

    if candidate is None or render_job is None:
        raise CandidateGenerationError("prepared candidate or render job no longer exists")

    clip = candidate.clip

    if render_job.error_code == "SUBMISSION_UNCERTAIN":
        raise CandidateGenerationError(
            "previous submission outcome is uncertain; recovery is required "
            "before another submission"
        )

    if candidate.status is not CandidateStatus.QUEUED:
        raise CandidateGenerationError(
            f"candidate must be QUEUED before submission; found {candidate.status.value}"
        )

    if render_job.status is not RenderJobStatus.QUEUED:
        raise CandidateGenerationError(
            f"render job must be QUEUED before submission; found {render_job.status.value}"
        )

    clip = candidate.clip
    if clip.status is not ClipStatus.PROMPT_READY:
        raise CandidateGenerationError(
            f"clip must be PROMPT_READY before submission; found {clip.status.value}"
        )

    client_id = f"h3-studio-{render_job.id}"

    metadata = dict(render_job.output_metadata_json)
    existing_client_id = metadata.get("submission_client_id")

    if existing_client_id is not None and existing_client_id != client_id:
        raise CandidateGenerationError("render job contains an inconsistent submission client id")

    if existing_client_id is None:
        metadata["submission_client_id"] = client_id
        render_job.output_metadata_json = metadata
        try:
            session.commit()
        except Exception:
            session.rollback()
            raise

    effective_input = prepared.workflow.metadata.get("comfyui_effective_input")
    if effective_input is not None and not effective_input.get("match", False):
        raise CandidateGenerationError("H3_REFERENCE_IDENTITY_PARITY_FAILED: graph input mismatch")

    try:
        submission = await client.submit(
            prepared.workflow.prompt,
            client_id=client_id,
        )
    except ComfyUISubmissionRejected as exc:
        assert_candidate_transition(candidate.status, CandidateStatus.FAILED)
        assert_render_job_transition(render_job.status, RenderJobStatus.FAILED)

        candidate.status = CandidateStatus.FAILED
        render_job.status = RenderJobStatus.FAILED
        render_job.completed_at = _utcnow()
        render_job.error_code = "SUBMISSION_REJECTED"
        render_job.error_message = str(exc)

        failure_metadata = dict(render_job.output_metadata_json)
        failure_metadata["node_error_ids"] = list(exc.node_error_ids)
        render_job.output_metadata_json = failure_metadata

        try:
            session.commit()
        except Exception:
            session.rollback()
            raise
        raise
    except ComfyUIError as exc:
        uncertainty_metadata = dict(render_job.output_metadata_json)
        uncertainty_metadata["submission_outcome"] = "UNCERTAIN"
        render_job.output_metadata_json = uncertainty_metadata
        render_job.error_code = "SUBMISSION_UNCERTAIN"
        render_job.error_message = str(exc)

        try:
            session.commit()
        except Exception:
            session.rollback()
            raise
        raise

    assert_render_job_transition(render_job.status, RenderJobStatus.SUBMITTED)
    assert_candidate_transition(candidate.status, CandidateStatus.GENERATING)
    assert_clip_transition(clip.status, ClipStatus.GENERATING)

    render_job.status = RenderJobStatus.SUBMITTED
    render_job.external_job_id = submission.prompt_id
    render_job.submitted_at = _utcnow()
    render_job.error_code = None
    render_job.error_message = None
    candidate.status = CandidateStatus.GENERATING
    clip.status = ClipStatus.GENERATING
    api_prompt_hash = _sha256_json(prepared.workflow.prompt)
    submission_metadata = dict(render_job.output_metadata_json)
    submission_metadata["api_prompt_sha256"] = api_prompt_hash
    submission_metadata["submission_evidence"] = {
        "provider": "COMFYUI",
        "prompt_id": submission.prompt_id,
        "client_id": client_id,
        "api_prompt_sha256": api_prompt_hash,
        "workflow_profile": prepared.workflow.metadata.get("workflow_profile_key"),
        "workflow_role": prepared.workflow.metadata.get("workflow_mode"),
        "video_context": prepared.workflow.metadata.get("video_context"),
        "audio_context": prepared.workflow.metadata.get("audio_context"),
    }
    render_job.output_metadata_json = submission_metadata
    command = session.scalar(
        select(ProductionCommand).where(ProductionCommand.candidate_id == candidate.id)
    )
    if command is not None:
        touch_command(
            session,
            command,
            stage="RENDERING",
            status="RUNNING",
            checkpoint={
                "prompt_id": submission.prompt_id,
                "api_prompt_sha256": api_prompt_hash,
            },
        )

    try:
        session.commit()
    except Exception:
        session.rollback()
        raise

    return submission


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _probe_video_duration(path: Path) -> float | None:
    """Read duration for evidence extraction without touching the source file."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        value = float(result.stdout.strip())
        return value if value > 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _probe_video_fps(path: Path) -> float | None:
    """Read the encoded frame rate for deterministic frame evidence."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=r_frame_rate", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        raw = result.stdout.strip()
        if "/" in raw:
            numerator, denominator = raw.split("/", 1)
            return float(numerator) / float(denominator)
        return float(raw) if raw else None
    except (OSError, ValueError, ZeroDivisionError, subprocess.SubprocessError):
        return None


def _tool_version(binary: str) -> str | None:
    try:
        result = subprocess.run(
            [binary, "-version"], capture_output=True, text=True, timeout=5, check=False
        )
        return (result.stdout or result.stderr).splitlines()[0][:240] or None
    except (OSError, subprocess.SubprocessError):
        return None


def record_candidate_generation_progress(
    session: Session,
    render_job_id: uuid.UUID,
    event: ComfyUIEvent,
) -> bool:
    """
    Persist one valid ComfyUI node-level progress event.

    RenderJob.progress represents the ratio from the latest accepted node-level
    ComfyUI progress event. It must not be interpreted as a mathematically exact
    whole-workflow completion percentage.
    """

    render_job = session.get(RenderJob, render_job_id)
    if render_job is None:
        raise CandidateGenerationError("render job does not exist")

    if event.event_type != "progress":
        return False

    if not render_job.external_job_id:
        raise CandidateGenerationError("render job has no external ComfyUI job id")

    if event.prompt_id != render_job.external_job_id:
        return False

    if render_job.status not in {
        RenderJobStatus.SUBMITTED,
        RenderJobStatus.RUNNING,
    }:
        return False

    candidate = render_job.candidate
    clip = candidate.clip

    if candidate.status is not CandidateStatus.GENERATING:
        raise CandidateGenerationError(
            f"candidate must be GENERATING while recording progress; found {candidate.status.value}"
        )

    if clip.status is not ClipStatus.GENERATING:
        raise CandidateGenerationError(
            f"clip must be GENERATING while recording progress; found {clip.status.value}"
        )

    if event.value is None or event.maximum is None:
        raise CandidateGenerationError("progress event must include value and maximum")

    if event.maximum <= 0:
        raise CandidateGenerationError("progress event maximum must be positive")

    ratio = event.value / event.maximum
    if ratio < 0 or ratio > 1:
        raise CandidateGenerationError("progress event ratio must be between 0 and 1")

    if render_job.status is RenderJobStatus.SUBMITTED:
        assert_render_job_transition(
            render_job.status,
            RenderJobStatus.RUNNING,
        )
        render_job.status = RenderJobStatus.RUNNING
        if render_job.started_at is None:
            render_job.started_at = _utcnow()

    render_job.progress = ratio

    metadata = dict(render_job.output_metadata_json)
    metadata["last_backend_state"] = JobState.RUNNING.value
    metadata["progress_semantics"] = "latest_node_ratio"
    metadata["progress_node_id"] = event.node_id
    metadata["progress_value"] = event.value
    metadata["progress_maximum"] = event.maximum
    render_job.output_metadata_json = metadata

    command = session.scalar(
        select(ProductionCommand).where(
            ProductionCommand.candidate_id == render_job.candidate_id
        )
    )
    if command is not None and command.status not in {"COMPLETE", "REVIEW_PENDING"}:
        touch_command(
            session,
            command,
            stage="RENDERING",
            status="RUNNING",
            checkpoint={
                "render_job_id": str(render_job.id),
                "progress": round(ratio, 6),
            },
        )

    _commit(session)
    return True


async def sync_candidate_generation(
    session: Session,
    client: ComfyUIClient,
    render_job_id: uuid.UUID,
    *,
    output_root: Path | None = None,
    evidence_root: Path | None = None,
) -> JobResult:
    """
    Synchronize one submitted render job with ComfyUI.

    This is deliberately idempotent for non-terminal backend states. It does
    not approve or canonicalize a Candidate; successful output stops at
    REVIEW_PENDING for human review.
    """

    render_job = session.get(RenderJob, render_job_id)
    if render_job is None:
        raise CandidateGenerationError("render job does not exist")

    candidate = render_job.candidate
    clip = candidate.clip

    if not render_job.external_job_id:
        raise CandidateGenerationError("render job has no external ComfyUI job id")

    if render_job.status not in {
        RenderJobStatus.SUBMITTED,
        RenderJobStatus.RUNNING,
    }:
        raise CandidateGenerationError(
            "render job must be SUBMITTED or RUNNING before synchronization; "
            f"found {render_job.status.value}"
        )

    if candidate.status is not CandidateStatus.GENERATING:
        raise CandidateGenerationError(
            f"candidate must be GENERATING before synchronization; found {candidate.status.value}"
        )

    if clip.status is not ClipStatus.GENERATING:
        raise CandidateGenerationError(
            f"clip must be GENERATING before synchronization; found {clip.status.value}"
        )

    result = await client.get_job(render_job.external_job_id)

    if result.state in {JobState.NOT_FOUND, JobState.PENDING}:
        metadata = dict(render_job.output_metadata_json)
        metadata["last_backend_state"] = result.state.value
        if result.queue_number is not None:
            metadata["queue_number"] = result.queue_number
        render_job.output_metadata_json = metadata
        _commit(session)
        return result

    if result.state is JobState.RUNNING:
        if render_job.status is RenderJobStatus.SUBMITTED:
            assert_render_job_transition(
                render_job.status,
                RenderJobStatus.RUNNING,
            )
            render_job.status = RenderJobStatus.RUNNING
            if render_job.started_at is None:
                render_job.started_at = _utcnow()

        metadata = dict(render_job.output_metadata_json)
        metadata["last_backend_state"] = JobState.RUNNING.value
        render_job.output_metadata_json = metadata
        _commit(session)
        return result

    if result.state is JobState.FAILED:
        _fail_generation(
            session,
            render_job,
            candidate,
            clip,
            error_code="COMFYUI_RENDER_FAILED",
            error_message=result.error_summary or "ComfyUI render failed",
            result=result,
        )
        return result

    if result.state is not JobState.SUCCEEDED:
        raise CandidateGenerationError(f"unsupported ComfyUI job state: {result.state.value}")

    # F9 Section 6: durable checkpoint between RENDERING and artifact
    # collection/QC, so a restart mid-collection can tell "ComfyUI already
    # finished" from "still rendering" without re-polling the job.
    command = session.scalar(
        select(ProductionCommand).where(ProductionCommand.candidate_id == candidate.id)
    )
    if command is not None and command.status not in {"COMPLETE", "REVIEW_PENDING"}:
        touch_command(session, command, stage="RENDER_COMPLETE", status="RUNNING")

    try:
        video_artifact, latent_artifact = _resolve_required_outputs(
            candidate,
            result,
        )
        video_path = _artifact_relative_path(video_artifact)
        latent_path = _artifact_relative_path(latent_artifact)
    except CandidateGenerationError as exc:
        _fail_generation(
            session,
            render_job,
            candidate,
            clip,
            error_code="OUTPUT_VALIDATION_FAILED",
            error_message=str(exc),
            result=result,
        )
        return result

    assert_render_job_transition(
        render_job.status,
        RenderJobStatus.SUCCEEDED,
    )
    assert_candidate_transition(
        candidate.status,
        CandidateStatus.RENDERED,
    )
    assert_candidate_transition(
        CandidateStatus.RENDERED,
        CandidateStatus.REVIEW_PENDING,
    )
    assert_clip_transition(
        clip.status,
        ClipStatus.REVIEW_PENDING,
    )

    artifacts = [_artifact_metadata(item) for item in result.artifacts]

    # Extract immutable, project-owned review evidence.  The artifact path is
    # still resolved from the exact ComfyUI result, never by searching for the
    # latest file on disk.
    continuity_frames: dict[str, Any] = {}
    rendered_video_sha256: str | None = None
    rendered_latent_sha256: str | None = None
    frame_extraction_error: str | None = None
    frame_evidence: list[dict[str, Any]] = []
    video_abs: Path | None = None
    try:
        if output_root is not None:
            raw_video = PurePosixPath(video_path)
            video_abs = (output_root / Path(*raw_video.parts)).resolve()
            if not video_abs.is_relative_to(output_root.resolve()) or not video_abs.is_file():
                video_abs = None
        if video_abs is not None and video_abs.is_file():
            rendered_video_sha256 = _sha256_file(video_abs)
            duration_sec = _probe_video_duration(video_abs)
            fps = _probe_video_fps(video_abs)
            if output_root is not None:
                latent_abs = (output_root / Path(*PurePosixPath(latent_path).parts)).resolve()
                if latent_abs.is_relative_to(output_root.resolve()) and latent_abs.is_file():
                    rendered_latent_sha256 = _sha256_file(latent_abs)
            evidence_base = evidence_root or video_abs.parent
            evidence_dir = (evidence_base / str(candidate.id)).resolve()
            if evidence_root is not None and not evidence_dir.is_relative_to(evidence_root.resolve()):
                raise CandidateGenerationError("candidate evidence path escapes project evidence root")
            evidence_dir.mkdir(parents=True, exist_ok=True)
            first_frame = evidence_dir / "first_frame.jpg"
            last_frame = evidence_dir / "last_frame.jpg"
            frame_errors: list[str] = []
            if not _extract_frame(video_abs, first_frame, percent=0, duration_sec=duration_sec, fps=fps):
                frame_errors.append("first_frame")
            if not _extract_frame(video_abs, last_frame, percent=100, duration_sec=duration_sec, fps=fps):
                frame_errors.append("last_frame")
            if first_frame.is_file():
                continuity_frames["first_frame"] = str(first_frame)
                continuity_frames["first_frame_sha256"] = _sha256_file(first_frame)
            if last_frame.is_file():
                continuity_frames["last_frame"] = str(last_frame)
                continuity_frames["last_frame_sha256"] = _sha256_file(last_frame)
                continuity_frames["last_frame_timestamp_sec"] = max(float(duration_sec or 0) - 0.1, 0.0)
            for percent in (0, 25, 50, 75, 100):
                frame = evidence_dir / f"frame_{percent:03d}.jpg"
                if not _extract_frame(video_abs, frame, percent=percent, duration_sec=duration_sec, fps=fps):
                    frame_errors.append(f"frame_{percent:03d}")
                if frame.is_file():
                    continuity_frames[f"frame_{percent:03d}"] = str(frame)
                    continuity_frames[f"frame_{percent:03d}_sha256"] = _sha256_file(frame)
                    timestamp_sec = round(
                        max(float(duration_sec or 0) * percent / 100, 0.0)
                        if percent < 100
                        else max(float(duration_sec or 0) - 0.1, 0.0),
                        6,
                    )
                    continuity_frames[f"frame_{percent:03d}_timestamp_sec"] = timestamp_sec
                    frame_evidence.append(
                        {
                            "percent": percent,
                            "path": str(frame),
                            "sha256": continuity_frames[f"frame_{percent:03d}_sha256"],
                            "timestamp_sec": timestamp_sec,
                            "frame_index": (
                                max(0, round(timestamp_sec * fps)) if fps else None
                            ),
                            "fps": fps,
                        }
                    )
            if frame_errors:
                raise CandidateGenerationError(
                    "FINAL_FRAME_EVIDENCE_FAILED: " + ", ".join(frame_errors),
                    code="FINAL_FRAME_EVIDENCE_FAILED",
                )

            first_12 = evidence_dir / "current_first_12"
            first_12.mkdir(exist_ok=True)
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(video_abs), "-frames:v", "12",
                    "-q:v", "2", str(first_12 / "%02d.jpg"),
                ],
                capture_output=True,
                timeout=15,
                check=False,
            )
            current_first = sorted(first_12.glob("*.jpg"))
            continuity_frames["current_first_12"] = [
                {"path": str(path), "sha256": _sha256_file(path)} for path in current_first
            ]

            previous = candidate.clip.previous_canonical_clip
            previous_candidate = previous.canonical_candidate if previous is not None else None
            previous_video = (
                Path(previous_candidate.canonical_video_path)
                if previous_candidate and previous_candidate.canonical_video_path
                else None
            )
            if previous_video is not None and previous_video.is_file():
                previous_12 = evidence_dir / "previous_last_12"
                previous_12.mkdir(exist_ok=True)
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-sseof", "-0.6", "-i", str(previous_video),
                        "-frames:v", "12", "-q:v", "2", str(previous_12 / "%02d.jpg"),
                    ],
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
                previous_last = sorted(previous_12.glob("*.jpg"))
                continuity_frames["previous_last_12"] = [
                    {"path": str(path), "sha256": _sha256_file(path)} for path in previous_last
                ]
    except Exception as exc:
        # A successful ComfyUI job is not complete evidence when frame
        # extraction failed. Keep the Candidate reviewable for diagnosis, but
        # preserve an explicit blocking evidence state instead of ``None``.
        frame_extraction_error = f"{type(exc).__name__}: {exc}"[:1000]

    required_frame_hashes = [
        f"frame_{percent:03d}_sha256" for percent in (0, 25, 50, 75, 100)
    ]
    frame_evidence_status = (
        "COMPLETE"
        if not frame_extraction_error
        and all(key in continuity_frames for key in required_frame_hashes)
        else "FAILED"
    )
    post_render_quality: dict[str, Any] = {}
    if video_abs is not None:
        from h3_studio.production.post_render_quality import (
            media_quality,
            temporal_drift_quality,
            visual_continuity_quality,
        )

        current_frames = [
            Path(str(continuity_frames[key]))
            for key in ("frame_000", "frame_025", "frame_050", "frame_075", "frame_100")
            if key in continuity_frames
        ]
        previous_frame: Path | None = None
        previous = candidate.clip.previous_canonical_clip
        previous_candidate = previous.canonical_candidate if previous is not None else None
        if previous_candidate is not None:
            raw_previous = (previous_candidate.output_metadata_json or {}).get("continuity_frames") or {}
            if isinstance(raw_previous, dict) and raw_previous.get("last_frame"):
                previous_frame = Path(str(raw_previous["last_frame"]))
        post_render_quality = {
            "media": media_quality(video_abs),
            "visual_continuity": visual_continuity_quality(
                previous_frame=previous_frame,
                current_frame=Path(str(continuity_frames["frame_000"]))
                if continuity_frames.get("frame_000")
                else None,
            ),
            "temporal": temporal_drift_quality(
                current_frames,
                transition_authorized=bool(
                    (candidate.qc_review_json or {}).get("temporal_transition_authorized", False)
                ),
            ),
        }

    candidate.status = CandidateStatus.REVIEW_PENDING
    candidate.video_path = video_path
    candidate.latent_path = latent_path
    candidate.rendered_at = _utcnow()
    candidate.output_metadata_json = {
        "backend_state": result.state.value,
        "artifacts": artifacts,
        "video_artifact": _artifact_metadata(video_artifact),
        "latent_artifact": _artifact_metadata(latent_artifact),
        "continuity_frames": continuity_frames,
        "rendered_video_sha256": rendered_video_sha256,
        "rendered_latent_sha256": rendered_latent_sha256,
        "final_frame_sha256": continuity_frames.get("last_frame_sha256"),
        "frame_evidence_status": frame_evidence_status,
        "frame_extraction_error": frame_extraction_error,
        "frame_extraction_tool": "ffmpeg (subprocess)",
        "frame_extraction_tool_version": _tool_version("ffmpeg"),
        "frame_evidence": frame_evidence,
        "quality_evidence": post_render_quality,
        "temporal_evidence_status": (
            (post_render_quality.get("temporal") or {}).get("status")
            if post_render_quality
            else "NOT_EVALUATED"
        ),
    }

    # F8 Section 2: raw H3 output vs continuation source vs delivery artifact
    # must be separately identifiable from the first render, not retrofitted
    # later. This does not overwrite the flat legacy path columns above.
    from h3_studio.production.artifact_model import CandidateArtifactSet

    is_silent = not (candidate.clip_spec_json or {}).get("dialogue_turns")
    candidate.audio_output_policy = (
        AudioOutputPolicy.H3_SILENT_GENERATIVE.value
        if is_silent
        else AudioOutputPolicy.H3_NATIVE_SPEECH.value
    )
    artifact_set = CandidateArtifactSet.from_candidate_output_metadata(
        str(candidate.id),
        candidate.output_metadata_json,
        video_path=video_path,
        latent_path=latent_path,
    )
    artifact_set = artifact_set.model_copy(
        update={
            "continuation_audio_policy": AudioOutputPolicy(candidate.audio_output_policy),
            "delivery_audio_policy": AudioOutputPolicy(candidate.audio_output_policy),
        }
    )
    candidate.artifact_set_json = artifact_set.to_provenance_dict()

    render_job.status = RenderJobStatus.SUCCEEDED
    render_job.progress = 1.0
    render_job.completed_at = _utcnow()
    render_job.error_code = None
    render_job.error_message = None

    job_metadata = dict(render_job.output_metadata_json)
    job_metadata["last_backend_state"] = result.state.value
    job_metadata["artifacts"] = artifacts
    render_job.output_metadata_json = job_metadata

    if post_render_quality:
        from h3_studio.db.models import CandidateQualityReportRecord
        from h3_studio.production.post_render_quality import candidate_quality_report

        report = candidate_quality_report(
            candidate_id=str(candidate.id),
            components=dict(post_render_quality),
        )
        candidate.qc_review_json = {
            **dict(candidate.qc_review_json or {}),
            "post_render_quality": report,
        }
        existing_report = session.scalar(
            select(CandidateQualityReportRecord).where(
                CandidateQualityReportRecord.candidate_id == candidate.id,
                CandidateQualityReportRecord.revision == 1,
            )
        )
        if existing_report is None:
            existing_report = CandidateQualityReportRecord(
                candidate_id=candidate.id,
                revision=1,
                overall_status=str(report["overall_status"]),
                components_json=dict(report["components"]),
                report_hash=hashlib.sha256(
                    json.dumps(report, sort_keys=True, default=str).encode("utf-8")
                ).hexdigest(),
            )
            session.add(existing_report)

    # Whisper is a post-render evidence job, not a pre-render gate.  Queue it
    # automatically so every real Candidate gets the same transcript path;
    # the idempotency key prevents a render-worker retry from duplicating it.
    try:
        from h3_studio.production.qc_jobs import enqueue_qc_job

        enqueue_qc_job(
            session,
            candidate,
            adapters=("whisper_timeline",),
            idempotency_key=(
                f"post-render-whisper:{candidate.id}:{rendered_video_sha256 or 'unknown'}"
            ),
        )
    except Exception:
        # A missing optional QC table/model must not erase the rendered
        # Candidate.  The review report remains NOT_EVALUATED and the error is
        # recorded as technical evidence for a later retry.
        candidate.qc_review_json = {
            **dict(candidate.qc_review_json or {}),
            "speech_qc_enqueue": {
                "status": "NOT_EVALUATED",
                "code": "SPEECH_QC_ENQUEUE_FAILED",
            },
        }

    clip.status = ClipStatus.REVIEW_PENDING

    # REVIEW_PENDING is the single actionable review event.  A separate
    # RENDER_READY event previously produced duplicate Discord review cards
    # for the same Candidate.
    enqueue_candidate_review_pending(
        session,
        candidate,
        body=(
            f"Clip {clip.clip_index}, Candidate {candidate.candidate_number} "
            "is ready for human review."
        ),
    )

    _complete_production_command_for_candidate(session, candidate)

    _commit(session)
    return result


def _resolve_required_outputs(
    candidate: Candidate,
    result: JobResult,
) -> tuple[OutputArtifact, OutputArtifact]:
    snapshot = candidate.workflow_snapshot_json
    if not isinstance(snapshot, dict):
        raise CandidateGenerationError("candidate workflow snapshot is not a mapping")
    snapshot_metadata = snapshot.get("metadata")
    if not isinstance(snapshot_metadata, dict):
        raise CandidateGenerationError("candidate workflow snapshot has no metadata")

    output_nodes = snapshot_metadata.get("output_nodes")
    if not isinstance(output_nodes, dict):
        raise CandidateGenerationError("candidate workflow snapshot has no semantic output nodes")

    video_node = output_nodes.get("video")
    latent_node = output_nodes.get("latent")

    if not isinstance(video_node, str) or not video_node:
        raise CandidateGenerationError("candidate workflow snapshot has no video output node")

    if not isinstance(latent_node, str) or not latent_node:
        raise CandidateGenerationError("candidate workflow snapshot has no latent output node")

    video_outputs = tuple(
        item
        for item in result.artifacts
        if item.node_id == video_node and item.storage_type == "output"
    )

    latent_outputs = tuple(
        item
        for item in result.artifacts
        if item.node_id == latent_node and item.storage_type == "output"
    )

    if len(video_outputs) != 1:
        raise CandidateGenerationError(
            "render must produce exactly one video artifact from "
            f"semantic video output node {video_node}; "
            f"found {len(video_outputs)}"
        )

    if len(latent_outputs) > 1:
        raise CandidateGenerationError(
            "render must produce exactly one AV latent artifact from "
            f"semantic latent output node {latent_node}; "
            f"found {len(latent_outputs)}"
        )

    if len(latent_outputs) == 1:
        latent_artifact = latent_outputs[0]
    else:
        latent_artifact = _derive_h3_latent_artifact(
            candidate,
            latent_node,
        )

    return video_outputs[0], latent_artifact


def _derive_h3_latent_artifact(
    candidate: Candidate,
    latent_node: str,
) -> OutputArtifact:
    """
    Resolve the deterministic output of H3 Motion Context Save Latent.

    MiniMaxH3MotionContextSaveLatent writes its AV latent to disk but
    ComfyUI history does not expose the node's returned STRING path as a
    standard file artifact. For this one known node contract, derive the
    exact output-relative path from the immutable runtime API snapshot.

    This is intentionally not a directory scan and never uses "latest".
    """

    snapshot = candidate.workflow_snapshot_json
    api_prompt = snapshot.get("api_prompt")

    if not isinstance(api_prompt, dict):
        raise CandidateGenerationError(
            "render produced no latent history artifact and candidate "
            "workflow snapshot has no API prompt"
        )

    node = api_prompt.get(latent_node)
    if not isinstance(node, dict):
        raise CandidateGenerationError(
            "render must produce exactly one AV latent artifact from "
            f"semantic latent output node {latent_node}; found 0"
        )

    if node.get("class_type") != "MiniMaxH3MotionContextSaveLatent":
        raise CandidateGenerationError(
            "render must produce exactly one AV latent artifact from "
            f"semantic latent output node {latent_node}; found 0"
        )

    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        raise CandidateGenerationError("H3 latent output node has no runtime inputs")

    filename_prefix = inputs.get("filename_prefix")
    clip_index = inputs.get("clip_index")

    if not isinstance(filename_prefix, str) or not filename_prefix.strip():
        raise CandidateGenerationError("H3 latent output node has invalid filename_prefix")

    if not isinstance(clip_index, int) or isinstance(clip_index, bool) or clip_index < 1:
        raise CandidateGenerationError("H3 latent output node has invalid clip_index")

    raw_prefix = filename_prefix.strip()

    if "\\" in raw_prefix:
        raise CandidateGenerationError("H3 latent filename_prefix contains an unsafe path")

    prefix = PurePosixPath(raw_prefix)

    if prefix.is_absolute() or ".." in prefix.parts or prefix.name in {"", ".", ".."}:
        raise CandidateGenerationError("H3 latent filename_prefix contains an unsafe path")

    filename = f"{prefix.name}_{clip_index:05d}.safetensors"

    parent = prefix.parent
    subfolder = "" if parent == PurePosixPath(".") else parent.as_posix()

    return OutputArtifact(
        node_id=latent_node,
        output_key="latent_path",
        filename=filename,
        subfolder=subfolder,
        storage_type="output",
        metadata={
            "resolution": ("deterministic_h3_save_latent_contract"),
            "history_reported": False,
        },
    )


def _artifact_relative_path(artifact: OutputArtifact) -> str:
    raw = f"{artifact.subfolder}/{artifact.filename}" if artifact.subfolder else artifact.filename

    if "\\" in raw:
        raise CandidateGenerationError("ComfyUI output artifact contains an unsafe path")

    path = PurePosixPath(raw)
    if path.is_absolute() or ".." in path.parts:
        raise CandidateGenerationError("ComfyUI output artifact contains an unsafe path")

    return path.as_posix()


def _artifact_metadata(artifact: OutputArtifact) -> dict[str, object]:
    return artifact.model_dump(mode="json")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def recompute_candidate_continuity_frames(
    candidate: Candidate,
    *,
    output_root: Path,
    evidence_root: Path,
) -> dict[str, Any] | None:
    """Retry continuity-frame evidence extraction for a Candidate whose raw
    video exists on disk but whose persisted ``continuity_frames`` are
    missing or incomplete (e.g. the render-time extraction ran before the
    output file was fully flushed, and left ``frame_evidence_status =
    FAILED`` with no recorded error).

    Reuses the same extraction primitives (``_extract_frame``,
    ``_sha256_file``, ffprobe duration/fps) the render-completion path
    uses, so recomputed evidence is byte-identical to what a successful
    first-pass extraction would have produced -- this never fabricates
    evidence, only re-derives it from the real rendered file. Returns the
    metadata fragment to merge into ``candidate.output_metadata_json``, or
    ``None`` if the raw video still cannot be resolved.

    Deliberately narrower than the render-completion path: it does not
    recompute ``latent`` hashes, ``frame_evidence`` (frame-index detail) or
    ``quality_evidence`` -- only the continuity-frame fields the review/
    approval ending-evidence check requires.
    """
    if not candidate.video_path:
        return None
    raw_video = PurePosixPath(candidate.video_path)
    video_abs = (output_root / Path(*raw_video.parts)).resolve()
    if not video_abs.is_relative_to(output_root.resolve()) or not video_abs.is_file():
        return None

    continuity_frames: dict[str, Any] = {}
    frame_extraction_error: str | None = None
    try:
        duration_sec = _probe_video_duration(video_abs)
        fps = _probe_video_fps(video_abs)
        evidence_dir = (evidence_root / str(candidate.id)).resolve()
        if not evidence_dir.is_relative_to(evidence_root.resolve()):
            raise CandidateGenerationError(
                "candidate evidence path escapes project evidence root"
            )
        evidence_dir.mkdir(parents=True, exist_ok=True)
        first_frame = evidence_dir / "first_frame.jpg"
        last_frame = evidence_dir / "last_frame.jpg"
        frame_errors: list[str] = []
        if not _extract_frame(video_abs, first_frame, percent=0, duration_sec=duration_sec, fps=fps):
            frame_errors.append("first_frame")
        if not _extract_frame(video_abs, last_frame, percent=100, duration_sec=duration_sec, fps=fps):
            frame_errors.append("last_frame")
        if first_frame.is_file():
            continuity_frames["first_frame"] = str(first_frame)
            continuity_frames["first_frame_sha256"] = _sha256_file(first_frame)
        if last_frame.is_file():
            continuity_frames["last_frame"] = str(last_frame)
            continuity_frames["last_frame_sha256"] = _sha256_file(last_frame)
            continuity_frames["last_frame_timestamp_sec"] = max(
                float(duration_sec or 0) - 0.1, 0.0
            )
        for percent in (0, 25, 50, 75, 100):
            frame = evidence_dir / f"frame_{percent:03d}.jpg"
            if not _extract_frame(video_abs, frame, percent=percent, duration_sec=duration_sec, fps=fps):
                frame_errors.append(f"frame_{percent:03d}")
            if frame.is_file():
                continuity_frames[f"frame_{percent:03d}"] = str(frame)
                continuity_frames[f"frame_{percent:03d}_sha256"] = _sha256_file(frame)
                timestamp_sec = round(
                    max(float(duration_sec or 0) * percent / 100, 0.0)
                    if percent < 100
                    else max(float(duration_sec or 0) - 0.1, 0.0),
                    6,
                )
                continuity_frames[f"frame_{percent:03d}_timestamp_sec"] = timestamp_sec
        if frame_errors:
            raise CandidateGenerationError(
                "FINAL_FRAME_EVIDENCE_FAILED: " + ", ".join(frame_errors),
                code="FINAL_FRAME_EVIDENCE_FAILED",
            )

        first_12 = evidence_dir / "current_first_12"
        first_12.mkdir(exist_ok=True)
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(video_abs), "-frames:v", "12",
                "-q:v", "2", str(first_12 / "%02d.jpg"),
            ],
            capture_output=True, timeout=15, check=False,
        )
        current_first = sorted(first_12.glob("*.jpg"))
        continuity_frames["current_first_12"] = [
            {"path": str(path), "sha256": _sha256_file(path)} for path in current_first
        ]

        previous = candidate.clip.previous_canonical_clip
        previous_candidate = previous.canonical_candidate if previous is not None else None
        previous_video = (
            Path(previous_candidate.canonical_video_path)
            if previous_candidate and previous_candidate.canonical_video_path
            else None
        )
        if previous_video is not None and previous_video.is_file():
            previous_12 = evidence_dir / "previous_last_12"
            previous_12.mkdir(exist_ok=True)
            subprocess.run(
                [
                    "ffmpeg", "-y", "-sseof", "-0.6", "-i", str(previous_video),
                    "-frames:v", "12", "-q:v", "2", str(previous_12 / "%02d.jpg"),
                ],
                capture_output=True, timeout=15, check=False,
            )
            previous_last = sorted(previous_12.glob("*.jpg"))
            continuity_frames["previous_last_12"] = [
                {"path": str(path), "sha256": _sha256_file(path)} for path in previous_last
            ]
    except Exception as exc:
        frame_extraction_error = f"{type(exc).__name__}: {exc}"[:1000]

    required_frame_hashes = [
        f"frame_{percent:03d}_sha256" for percent in (0, 25, 50, 75, 100)
    ]
    frame_evidence_status = (
        "COMPLETE"
        if not frame_extraction_error
        and all(key in continuity_frames for key in required_frame_hashes)
        else "FAILED"
    )
    return {
        "continuity_frames": continuity_frames,
        "rendered_video_sha256": _sha256_file(video_abs),
        "final_frame_sha256": continuity_frames.get("last_frame_sha256"),
        "frame_evidence_status": frame_evidence_status,
        "frame_extraction_error": frame_extraction_error,
    }


def _fail_generation(
    session: Session,
    render_job: RenderJob,
    candidate: Candidate,
    clip: Clip,
    *,
    error_code: str,
    error_message: str,
    result: JobResult,
) -> None:
    assert_render_job_transition(
        render_job.status,
        RenderJobStatus.FAILED,
    )
    assert_candidate_transition(
        candidate.status,
        CandidateStatus.FAILED,
    )
    assert_clip_transition(
        clip.status,
        ClipStatus.PROMPT_READY,
    )

    candidate.status = CandidateStatus.FAILED
    render_job.status = RenderJobStatus.FAILED
    render_job.completed_at = _utcnow()
    render_job.error_code = error_code
    render_job.error_message = error_message

    metadata = dict(render_job.output_metadata_json)
    metadata["last_backend_state"] = result.state.value
    metadata["artifacts"] = [_artifact_metadata(item) for item in result.artifacts]
    render_job.output_metadata_json = metadata

    clip.status = ClipStatus.PROMPT_READY
    _fail_production_command_for_candidate(session, candidate, error_code, error_message)
    _commit(session)


def _complete_production_command_for_candidate(session: Session, candidate: Candidate) -> None:
    """Close the durable Phase-B command when its candidate reaches review."""
    command = session.scalar(
        select(ProductionCommand).where(ProductionCommand.candidate_id == candidate.id)
    )
    if command is None:
        return
    touch_command(
        session,
        command,
        stage="REVIEW_PENDING",
        status="REVIEW_PENDING",
        checkpoint={"candidate_id": str(candidate.id)},
    )
    command.status = "COMPLETE"
    command.current_stage = "REVIEW_PENDING"
    command.completed_at = _utcnow()
    command.retryable = False
    command.result_json = {"candidate_id": str(candidate.id), "status": "REVIEW_PENDING"}
    command.claimed_at = None


def _fail_production_command_for_candidate(
    session: Session,
    candidate: Candidate,
    error_code: str,
    error_message: str,
) -> None:
    command = session.scalar(
        select(ProductionCommand).where(ProductionCommand.candidate_id == candidate.id)
    )
    if command is None:
        return
    touch_command(
        session,
        command,
        stage="FAILED",
        status="RECOVERABLE",
        error_code=error_code,
        safe_diagnostic=error_message,
        checkpoint={"candidate_id": str(candidate.id)},
    )
    command.status = "FAILED"
    command.current_stage = "FAILED"
    command.error_code = error_code
    command.error_message = error_message[:1000]
    command.retryable = True
    command.claimed_at = None


def _commit(session: Session) -> None:
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise


def _final_frame_tail_offset_sec(fps: float | None) -> float:
    """Safe distance to seek back from a video's nominal duration to land on
    its actual final decodable frame.

    On this project's current ffmpeg build, both ``-sseof -0.1`` and a
    plain fixed ``-ss (duration - 0.1)`` unreliably land past the last
    frame's presentation timestamp for lower-fps video (e.g. 8fps: the
    final frame starts at ``duration - 1/fps``, so a 0.1s tail is too
    small) -- ffmpeg then decodes nothing and reports success with an
    empty output file. A tail of 1.5 frame periods (never below 0.1s)
    reliably lands on the last frame across the fps values this evidence
    pipeline has been tested against (8fps, 24fps), without materially
    changing "final frame" semantics -- it is still the terminal frame
    region, the same tolerance ``last_frame_timestamp_sec`` already uses
    elsewhere in this module.
    """
    if fps and fps > 0:
        return max(1.5 / fps, 0.1)
    return 0.2


def _extract_frame(
    video_path: Path,
    output_path: Path,
    *,
    percent: int,
    duration_sec: float | None,
    fps: float | None = None,
) -> bool:
    """Extract one deterministic frame and reject stale/empty output files."""
    output_path.unlink(missing_ok=True)
    if percent >= 100:
        if duration_sec and duration_sec > 0:
            target = max(duration_sec - _final_frame_tail_offset_sec(fps), 0.0)
            seek = ["-ss", f"{target:.3f}"]
        else:
            # No trusted duration -- fall back to ffmpeg's own EOF-relative
            # seek (unreliable in isolation, per the above, but strictly
            # better than refusing to attempt extraction at all).
            seek = ["-sseof", "-0.1"]
    else:
        seek = ["-ss", f"{max(float(duration_sec or 5.0) * percent / 100, 0.0):.3f}"]
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-y", *seek, "-i", str(video_path),
                "-frames:v", "1", "-q:v", "2", str(output_path),
            ],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and output_path.is_file() and output_path.stat().st_size > 0
