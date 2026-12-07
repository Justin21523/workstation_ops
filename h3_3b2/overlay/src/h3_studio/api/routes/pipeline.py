from __future__ import annotations

import asyncio
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.api.routes.planning import (
    AutoPrepareNextRequest,
    auto_prepare_next_candidate,
)
from h3_studio.core.config import resolve_runtime_first_enabled
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    PipelineRun,
    PipelineRunEvent,
    RenderJob,
    WorkflowProfile,
)
from h3_studio.domain.enums import CandidateStatus, ProductionStatus, RenderJobStatus
from h3_studio.domain.settings import resolve_effective_settings
from h3_studio.domain.state_machine import assert_render_job_transition
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.errors import ComfyUIError
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.production.candidate_generation import (
    queue_prepared_candidate_generation,
    restore_prepared_candidate_generation,
    submit_prepared_candidate_generation,
)
from h3_studio.production.candidate_lifecycle import (
    CandidateLifecycleError,
    start_fresh_production_attempt,
)
from h3_studio.production.continuous_production import normalize_automation_mode
from h3_studio.production.episode_resume import (
    EpisodeResumeError,
    resolve_episode_resume_point,
)
from h3_studio.production.feasibility_preflight import (
    DETERMINISTICALLY_INFEASIBLE,
    build_preflight_evidence,
    merge_preflight_evidence_into,
)
from h3_studio.production.history import (
    ProductionHistoryError,
    delete_non_authoritative_candidate,
    delete_production_suffix,
    production_history_impact,
    reset_episode_production_history,
)
from h3_studio.production.next_target import resolve_next_production_target
from h3_studio.production.pipeline_authority import is_pipeline_run_authoritatively_active
from h3_studio.production.production_context import build_production_context
from h3_studio.production.reference_authority import (
    ReferenceAuthorityError,
    reference_preset_injections,
    resolve_effective_reference_preset,
    resolve_reference_preset_source,
    validate_reference_preset,
)
from h3_studio.production.reference_staging import (
    ReferenceStagingError,
    stage_candidate_references,
    stage_reference_injections,
)
from h3_studio.production.workflow_selection import resolve_candidate_workflow
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

router = APIRouter(prefix="/pipeline", tags=["pipeline"])


class ProductionHistoryConfirmation(BaseModel):
    confirmation: str = Field(min_length=1, max_length=100)


@router.get("/episodes/{episode_id}/history-impact")
def episode_history_impact(
    episode_id: uuid.UUID,
    request: Request,
    from_clip_index: int = 1,
) -> dict[str, object]:
    with _factory(request)() as session:
        try:
            impact = production_history_impact(session, episode_id, from_clip_index=from_clip_index)
        except ProductionHistoryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "episode_id": str(impact.episode_id),
        "clip_ids": [str(item) for item in impact.clip_ids],
        "candidate_ids": [str(item) for item in impact.candidate_ids],
        "render_job_ids": [str(item) for item in impact.render_job_ids],
        "has_canonical": impact.has_canonical,
        "active_jobs": [str(item) for item in impact.active_jobs],
    }


@router.post("/episodes/{episode_id}/delete-from/{from_clip_index}")
def delete_episode_suffix(
    episode_id: uuid.UUID,
    from_clip_index: int,
    payload: ProductionHistoryConfirmation,
    request: Request,
) -> dict[str, object]:
    settings = request.app.state.settings
    with _factory(request)() as session:
        try:
            report = delete_production_suffix(
                session,
                episode_id,
                from_clip_index,
                confirmation=payload.confirmation,
                owned_file_roots=(
                    settings.resolved_candidate_video_root,
                    settings.resolved_candidate_latent_root,
                    settings.resolved_canonical_video_root,
                    settings.resolved_canonical_latent_root,
                    settings.resolved_comfyui_output_root,
                ),
            )
        except ProductionHistoryError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "episode_id": str(report.episode_id),
        "deleted_clip_ids": [str(item) for item in report.deleted_clip_ids],
        "deleted_candidate_ids": [str(item) for item in report.deleted_candidate_ids],
        "deleted_files": list(report.deleted_files),
        "restored_canonical_clip_id": (
            str(report.restored_canonical_clip_id)
            if report.restored_canonical_clip_id
            else None
        ),
    }


@router.post("/episodes/{episode_id}/reset-production-history")
def reset_episode_history(
    episode_id: uuid.UUID,
    payload: ProductionHistoryConfirmation,
    request: Request,
) -> dict[str, object]:
    settings = request.app.state.settings
    with _factory(request)() as session:
        try:
            report = reset_episode_production_history(
                session,
                episode_id,
                confirmation=payload.confirmation,
                owned_file_roots=(
                    settings.resolved_candidate_video_root,
                    settings.resolved_candidate_latent_root,
                    settings.resolved_canonical_video_root,
                    settings.resolved_canonical_latent_root,
                    settings.resolved_comfyui_output_root,
                ),
            )
        except ProductionHistoryError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "episode_id": str(report.episode_id),
        "deleted_clip_ids": [str(item) for item in report.deleted_clip_ids],
        "deleted_candidate_ids": [str(item) for item in report.deleted_candidate_ids],
        "deleted_files": list(report.deleted_files),
        "restored_canonical_clip_id": None,
    }


@router.delete("/candidates/{candidate_id}")
def delete_candidate_history(candidate_id: uuid.UUID, request: Request) -> dict[str, object]:
    """Delete one terminal non-authoritative Candidate through the backend."""
    settings = request.app.state.settings
    with _factory(request)() as session:
        try:
            report = delete_non_authoritative_candidate(
                session,
                candidate_id,
                owned_file_roots=(
                    settings.resolved_candidate_video_root,
                    settings.resolved_candidate_latent_root,
                    settings.resolved_comfyui_output_root,
                ),
            )
        except ProductionHistoryError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "candidate_id": str(report.candidate_id),
        "deleted": report.deleted,
        "deleted_files": list(report.deleted_files),
    }


@router.post("/clips/{clip_id}/start-fresh")
def start_fresh_clip_attempt(clip_id: uuid.UUID, request: Request) -> dict[str, object]:
    with _factory(request)() as session:
        try:
            return start_fresh_production_attempt(session, clip_id)
        except CandidateLifecycleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/candidates/{candidate_id}/stage-references")
def stage_candidate_reference_media(candidate_id: uuid.UUID, request: Request) -> dict[str, object]:
    with _factory(request)() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        try:
            result = stage_candidate_references(
                candidate,
                project_root=request.app.state.settings.resolved_project_root,
                input_root=request.app.state.settings.comfyui_input_root,
            )
        except ReferenceStagingError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"candidate_id": str(candidate_id), **result}


@router.post("/episodes/{episode_id}/stage-required-references")
def stage_required_episode_references(episode_id: uuid.UUID, request: Request) -> dict[str, object]:
    """Stage current START identity references without creating a Candidate."""
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        try:
            preset, source = resolve_reference_preset_source(
                session, episode.project_id, episode=episode
            )
            injections = reference_preset_injections(session, preset)
            required = tuple(item for item in injections if item.slot_kind.value == "PICTURE")
            staged = stage_reference_injections(
                session,
                required,
                project_root=request.app.state.settings.resolved_project_root,
                input_root=request.app.state.settings.comfyui_input_root,
            )
        except (ReferenceAuthorityError, ReferenceStagingError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "episode_id": str(episode_id),
            "preset_id": str(preset.id),
            "preset_key": preset.key,
            "preset_source": source,
            "required_for_current_start": [item.slot_index for item in required],
            "staged": list(staged.records),
            "ready": staged.ready,
        }


@router.get("/episodes/{episode_id}/production-context")
async def production_context(episode_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """Return the one read model shared by Console and Candidate preparation."""
    runtime_payload: dict[str, Any] = {}
    runtime_service = getattr(request.app.state, "runtime_service", None)
    if runtime_service is not None:
        try:
            runtime = await runtime_service.status()
            runtime_payload = {
                "llm_available": runtime.llm_available,
                "comfyui_available": runtime.comfyui_available,
                "mode": runtime.mode.value,
                "switching": runtime.switching,
                "llm_ownership": runtime.llm_ownership,
                "comfyui_ownership": runtime.comfyui_ownership,
            }
        except Exception:
            runtime_payload = {}
    with request.app.state.session_factory() as session:
        try:
            return build_production_context(
                session,
                episode_id,
                runtime=runtime_payload,
                application_settings=request.app.state.settings,
            )
        except ValueError as exc:
            if str(exc) == "episode does not exist":
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            raise HTTPException(status_code=409, detail=str(exc)) from exc


def _next_target_response(target: Any) -> dict[str, Any]:
    selection = target.selection
    contexts = {
        "video": None if selection.role.value == "START" else 22,
        "audio": None
        if selection.role.value == "START"
        else (5 if selection.role.value == "SPEAKER_FIX" else 22),
    }
    return {
        "status": "READY",
        "episode_id": str(target.episode_id),
        "clip_id": str(target.clip_id) if target.clip_id else None,
        "clip_index": target.clip_index,
        "last_canonical_clip_id": (
            str(target.last_canonical_clip_id) if target.last_canonical_clip_id else None
        ),
        "last_canonical_candidate_id": (
            str(target.last_canonical_candidate_id) if target.last_canonical_candidate_id else None
        ),
        "load_latent_path": target.load_latent_path,
        "save_clip_index": target.save_clip_index,
        "actual_ending_state": target.actual_ending_state,
        "workflow_set_key": selection.workflow_set.key,
        "workflow_set_name": selection.workflow_set.display_name,
        "role": selection.role.value,
        "profile_key": selection.profile.key,
        "profile_name": selection.profile.display_name,
        "reason": (
            "First Clip; no previous approved canonical."
            if selection.role.value == "START"
            else "Previous approved canonical is the continuation source."
        ),
        "video_context": contexts["video"],
        "audio_context": contexts["audio"],
    }


@router.get("/episodes/{episode_id}/next-production-target")
def next_production_target(episode_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """Resolve the next Clip from canonical state without creating or submitting it."""
    with _factory(request)() as session:
        try:
            return _next_target_response(
                resolve_next_production_target(
                    session,
                    episode_id,
                    runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
                )
            )
        except EpisodeResumeError as exc:
            if str(exc) == "episode does not exist":
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            is_ending_audit = "actual ending state" in str(exc)
            return {
                "status": "BLOCKED",
                "episode_id": str(episode_id),
                "code": (
                    "ACTUAL_ENDING_STATE_AUDIT_REQUIRED"
                    if is_ending_audit
                    else "CANONICAL_RESUME_BLOCKED"
                ),
                "detail": str(exc),
                "action": (
                    "Review and amend approved ending state" if is_ending_audit else "Open Review"
                ),
            }
        except ValueError as exc:
            return {
                "status": "BLOCKED",
                "episode_id": str(episode_id),
                "code": "WORKFLOW_RESOLUTION_BLOCKED",
                "detail": str(exc),
                "action": "Open Project / Episode",
            }


@router.get("/clips/{clip_id}/workflow-selection")
def clip_workflow_selection(clip_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """Return the authoritative role/profile for a clip without accepting UI overrides."""
    with request.app.state.session_factory() as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(status_code=404, detail="clip does not exist")
        try:
            profiles = ensure_builtin_workflow_profiles(session, clip.episode.project)
            selection = resolve_candidate_workflow(
                clip.episode.project,
                clip.episode,
                clip_index=clip.clip_index,
                profiles=profiles,
                session=session,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        contexts: dict[str, int | None] = {"video": None, "audio": None}
        if selection.role.value == "CONTINUE":
            contexts = {"video": 22, "audio": 22}
        elif selection.role.value == "SPEAKER_FIX":
            contexts = {"video": 22, "audio": 5}
        return {
            "workflow_set_key": selection.workflow_set.key,
            "workflow_set_name": selection.workflow_set.display_name,
            "role": selection.role.value,
            "profile_key": selection.profile.key,
            "profile_name": selection.profile.display_name,
            "reason": (
                "First Clip; no previous canonical."
                if selection.role.value == "START"
                else "Previous approved canonical available."
            ),
            "video_context": contexts["video"],
            "audio_context": contexts["audio"],
        }


@router.get("/clips/{clip_id}/preflight")
async def clip_preflight(clip_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """Backend-authoritative readiness summary for the normal Production workspace."""
    runtime_payload: dict[str, Any] = {}
    runtime_service = getattr(request.app.state, "runtime_service", None)
    if runtime_service is not None:
        try:
            runtime = await runtime_service.status()
            runtime_payload = {
                "llm_available": runtime.llm_available,
                "comfyui_available": runtime.comfyui_available,
                "switching": runtime.switching,
                "llm_ownership": runtime.llm_ownership,
                "comfyui_ownership": runtime.comfyui_ownership,
                "state": runtime.state,
                "owner": runtime.owner,
            }
        except Exception:
            runtime_payload = {}
    with request.app.state.session_factory() as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(status_code=404, detail="clip does not exist")
        context = build_production_context(
            session,
            clip.episode_id,
            runtime=runtime_payload,
            application_settings=request.app.state.settings,
        )
        active = context.get("active_candidate") or {}
        compatibility_checks = []
        for item in context["preflight"]["checks"]:
            domain = item.get("domain")
            status = item.get("status")
            # Preserve the old endpoint's response vocabulary for clients
            # that still read its rows, while `ready` remains the shared
            # authoritative boolean above.
            if domain == "ComfyUI" and status == "BLOCKED":
                status = "WARNING"
            if domain == "Local LLM" and status == "RESOURCE_TRANSITION_REQUIRED":
                status = "BLOCKED"
            if domain == "Local LLM" and active.get("id") and status == "BLOCKED":
                status = "WARNING"
            compatibility_checks.append(
                {
                    **item,
                    "status": status,
                    "label": (
                        "Local LLM readiness"
                        if domain == "Local LLM"
                        else "ComfyUI readiness"
                        if domain == "ComfyUI"
                        else "Reference Preset"
                        if domain == "References"
                        else item.get("label")
                    ),
                }
            )
        compatibility_checks.append(
            {
                "status": "READY" if context.get("workflow_role") else "BLOCKED",
                "code": "WORKFLOW_ROLE",
                "label": "Workflow role",
                "detail": (
                    f"{context.get('workflow_role')}: "
                    f"{context.get('resolved_profile', {}).get('key') or 'unresolved'}"
                ),
                "domain": "Workflow",
            }
        )
        if context.get("workflow_role") == "START":
            compatibility_checks.extend(
                [
                    {
                        "status": "NOT_APPLICABLE",
                        "code": "START_VIDEO_CONTEXT",
                        "label": "Video Context",
                        "detail": "START does not use continuation video context.",
                        "domain": "Continuity",
                    },
                    {
                        "status": "NOT_APPLICABLE",
                        "code": "START_AUDIO_CONTEXT",
                        "label": "Audio Context",
                        "detail": "START does not use continuation audio context.",
                        "domain": "Continuity",
                    },
                ]
            )
        # `ready` is retained for older API consumers that used this endpoint
        # as a workflow/reference probe.  New callers must use the explicit
        # planning_ready/render_ready fields, which are produced by the shared
        # ProductionContext and include story, continuity and runtime gates.
        legacy_ready = not any(
            item.get("status") in {"BLOCKED", "ERROR"}
            and item.get("domain") in {"References", "Workflow"}
            for item in compatibility_checks
        )
        return {
            "clip_id": str(clip.id),
            "ready": bool(legacy_ready),
            "planning_ready": bool(context["planning_readiness"]["ready"]),
            "render_ready": bool(context["render_readiness"]["ready"]),
            "checks": compatibility_checks,
            "render_preflight": context.get("render_preflight"),
        }

    # Kept below for source compatibility while all callers use the shared
    # resolver above.  It is intentionally unreachable and will be removed in
    # the next cleanup once downstream clients have migrated.
    with request.app.state.session_factory() as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(status_code=404, detail="clip does not exist")
        checks: list[dict[str, Any]] = []

        def add(status: str, label: str, detail: str, action: str | None = None) -> None:
            checks.append({"status": status, "label": label, "detail": detail, "action": action})

        # 1. Backend health
        add("READY", "Backend health", "Database and API services operational.")

        # 2. Story readiness
        if clip.episode.acts:
            add("READY", "Story readiness", f"{len(clip.episode.acts)} Act(s) available")
        else:
            add(
                "BLOCKED",
                "Story readiness",
                "Create at least one Act/Scene/Beat.",
                "Open Story",
            )

        # 3. Current Clip
        add("READY", "Current Clip", f"Clip {clip.clip_index}")

        # 4. & 5. Workflow Set & resolved workflow role/profile
        selection = None
        try:
            profiles = ensure_builtin_workflow_profiles(session, clip.episode.project)
            selection = resolve_candidate_workflow(
                clip.episode.project,
                clip.episode,
                clip_index=clip.clip_index,
                profiles=profiles,
                session=session,
            )
            add("READY", "Workflow Set", f"{selection.workflow_set.display_name}")
            add(
                "READY",
                "Workflow role",
                f"{selection.role.value}: {selection.profile.display_name}",
            )
        except ValueError as exc:
            add("BLOCKED", "Workflow Set", str(exc), "Open Project / Episode")
            add(
                "BLOCKED",
                "Workflow role",
                "Workflow selection is blocked.",
                "Open Project / Episode",
            )

        # 6., 7., 8., & 9. ReferencePreset, ReferencePreset validation,
        # required locked references, Subject/Entity/Speaker/Voice bindings
        try:
            active_preset = resolve_effective_reference_preset(session, clip.episode.project_id)
        except ReferenceAuthorityError:
            active_preset = None

        if active_preset is None:
            add(
                "BLOCKED",
                "Reference Preset",
                "No active Reference Preset is configured.",
                "Open References",
            )
            add(
                "BLOCKED",
                "Reference Preset validation",
                "Validation cannot run without an active preset.",
                "Open References",
            )
            add(
                "BLOCKED",
                "required locked references",
                "No references configured.",
                "Open References",
            )
            add(
                "BLOCKED",
                "Subject/Entity/Speaker/Voice bindings",
                "Bindings cannot be validated.",
                "Open References",
            )
        elif not active_preset.is_locked:
            add(
                "BLOCKED",
                "Reference Preset",
                f"{active_preset.display_name} is active but not locked.",
                "Open References",
            )
            add(
                "BLOCKED",
                "Reference Preset validation",
                "Preset is unlocked.",
                "Open References",
            )
            add(
                "BLOCKED",
                "required locked references",
                "References are unlocked.",
                "Open References",
            )
            add(
                "BLOCKED",
                "Subject/Entity/Speaker/Voice bindings",
                "Bindings are unlocked.",
                "Open References",
            )
        else:
            add(
                "READY",
                "Reference Preset",
                f"{active_preset.display_name} v{active_preset.version}",
            )
            readiness = validate_reference_preset(session, active_preset)
            if readiness.status == "BLOCKING":
                add(
                    "BLOCKED",
                    "Reference Preset validation",
                    "; ".join(readiness.issues) or "Preset is not production-ready.",
                    "Open References",
                )
                binding_issues = [
                    iss
                    for iss in readiness.issues
                    if any(x in iss for x in ("speaker", "subject", "voice", "binding", "mismatch"))
                ]
                if binding_issues:
                    add(
                        "BLOCKED",
                        "Subject/Entity/Speaker/Voice bindings",
                        "; ".join(binding_issues),
                        "Open References",
                    )
                else:
                    add("READY", "Subject/Entity/Speaker/Voice bindings", "Bindings validated.")
                add(
                    "READY",
                    "required locked references",
                    f"{readiness.locked_references} locked ReferenceVersion(s)",
                )
            else:
                add("READY", "Reference Preset validation", "Preset passes validation checks.")
                add(
                    "READY",
                    "Subject/Entity/Speaker/Voice bindings",
                    "All character identity and voice locks are validated.",
                )
                add(
                    "READY",
                    "required locked references",
                    f"{readiness.locked_references} locked ReferenceVersion(s)",
                )
                if readiness.warnings:
                    add(
                        "WARNING",
                        "Reference Preset validation",
                        "; ".join(readiness.warnings),
                        "Open References",
                    )

        # 10. & 11. previous canonical & latent chain
        if clip.clip_index == 1:
            add(
                "NOT_APPLICABLE",
                "Previous canonical",
                "START Clip does not load previous latent.",
            )
            add("READY", "Latent chain", "START -> current Candidate SAVE target")
            add("NOT_APPLICABLE", "Video Context", "Not applicable to START.")
            add("NOT_APPLICABLE", "Audio Context", "Not applicable to START.")
        elif clip.previous_canonical_clip_id is not None:
            add("READY", "Previous canonical", "Approved canonical source is available.")
            add(
                "READY",
                "Latent chain",
                "LOAD previous approved canonical -> SAVE current Candidate",
            )
            defaults = (
                dict(selection.profile.runtime_config_json or {}) if selection is not None else {}
            )
            default_context = (
                5 if selection is not None and selection.role.value == "SPEAKER_FIX" else 22
            )
            v_ctx = str(defaults.get("video_context", 22))
            a_ctx = str(defaults.get("audio_context", default_context))
            add("READY", "Video Context", v_ctx)
            add("READY", "Audio Context", a_ctx)
        else:
            add(
                "BLOCKED",
                "Previous canonical",
                "Continuation Clip needs an approved previous canonical.",
                "Open Review",
            )
            add(
                "BLOCKED",
                "Latent chain",
                "No approved previous latent can be loaded.",
                "Open Review",
            )
            add(
                "BLOCKED",
                "Video Context",
                "No approved previous source for context.",
                "Open Review",
            )
            add(
                "BLOCKED",
                "Audio Context",
                "No approved previous source for context.",
                "Open Review",
            )

        # 12. & 13. Local LLM readiness & ComfyUI readiness
        runtime_service = getattr(request.app.state, "runtime_service", None)
        if runtime_service is None:
            add(
                "BLOCKED",
                "Local LLM readiness",
                "Runtime service not initialized.",
                "Retry / Runtime controls",
            )
            add(
                "BLOCKED",
                "ComfyUI readiness",
                "Runtime service not initialized.",
                "Retry / Runtime controls",
            )
        else:
            try:
                runtime = await runtime_service.status()
                active_candidate = next(
                    (
                        candidate
                        for candidate in reversed(clip.candidates)
                        if candidate.status
                        not in {
                            CandidateStatus.REJECTED,
                            CandidateStatus.ABORTED,
                            CandidateStatus.FAILED,
                        }
                    ),
                    None,
                )
                render_phase = active_candidate is not None and active_candidate.status in {
                    CandidateStatus.PREPARED,
                    CandidateStatus.QUEUED,
                    CandidateStatus.GENERATING,
                    CandidateStatus.RENDERED,
                    CandidateStatus.REVIEW_PENDING,
                    CandidateStatus.APPROVED,
                }

                # 1. Local LLM Readiness Check
                if runtime.llm_available:
                    add("READY", "Local LLM readiness", "llama.cpp is reachable.")
                else:
                    if render_phase:
                        add(
                            "WARNING",
                            "Local LLM readiness",
                            "Local LLM is offline but not required for rendering.",
                            "Retry / Runtime controls",
                        )
                    elif runtime.llm_ownership == "APP_MANAGED":
                        add(
                            "RESOURCE_TRANSITION_REQUIRED",
                            "Local LLM readiness",
                            "Local LLM is app-managed and can be started automatically.",
                            "Retry / Runtime controls",
                        )
                    else:
                        add(
                            "BLOCKED",
                            "Local LLM readiness",
                            "llama.cpp is not currently reachable.",
                            "Retry / Runtime controls",
                        )

                # 2. ComfyUI Readiness Check
                if runtime.comfyui_available:
                    add("READY", "ComfyUI readiness", "ComfyUI is reachable.")
                else:
                    if not render_phase:
                        add(
                            "WARNING",
                            "ComfyUI readiness",
                            "ComfyUI is offline but not required for planning.",
                            "Retry / Runtime controls",
                        )
                    elif runtime.comfyui_ownership == "APP_MANAGED":
                        add(
                            "RESOURCE_TRANSITION_REQUIRED",
                            "ComfyUI readiness",
                            "ComfyUI is app-managed and can be started automatically.",
                            "Retry / Runtime controls",
                        )
                    else:
                        add(
                            "BLOCKED",
                            "ComfyUI readiness",
                            "ComfyUI is not currently reachable.",
                            "Retry / Runtime controls",
                        )

            except Exception as exc:
                add("ERROR", "Local LLM readiness", str(exc), "Retry / Runtime controls")
                add("ERROR", "ComfyUI readiness", str(exc), "Retry / Runtime controls")

        # 14. ClipSpec / Prompt validation
        clip_spec_valid = False
        spec = None
        prepared_candidate = next(
            (
                candidate
                for candidate in reversed(clip.candidates)
                if candidate.status
                not in {CandidateStatus.REJECTED, CandidateStatus.ABORTED, CandidateStatus.FAILED}
            ),
            None,
        )
        candidate_spec = prepared_candidate.clip_spec_json if prepared_candidate else None
        if candidate_spec:
            try:
                from h3_studio.planning.schemas import ExecutableClipSpec

                spec = ExecutableClipSpec.model_validate(candidate_spec)
                clip_spec_valid = True
                add(
                    "READY",
                    "ClipSpec / Prompt validation",
                    "Planned ClipSpec and Prompt are valid.",
                )
            except Exception as exc:
                add(
                    "BLOCKED",
                    "ClipSpec / Prompt validation",
                    f"Planned ClipSpec is invalid: {exc}",
                    "Re-plan Clip",
                )
        else:
            add(
                "READY",
                "ClipSpec / Prompt validation",
                "No ClipSpec planned yet (will be generated by LLM).",
            )

        if clip_spec_valid and spec is not None:
            try:
                from h3_studio.planning.prompt_master import PromptMaster

                PromptMaster().format(spec)
            except Exception as exc:
                checks[-1] = {
                    "status": "BLOCKED",
                    "label": "ClipSpec / Prompt validation",
                    "detail": f"PromptMaster formatting failed: {exc}",
                    "action": "Re-plan Clip",
                }

        # 15., 16., 17., 18., 19., 20. & 21. resolution, duration, FPS, audio sample rate, seed
        if selection is not None:
            resolution = clip.episode.settings_json.get(
                "resolution", clip.episode.project.settings_json.get("resolution", "736x416")
            )
            fps = clip.episode.settings_json.get(
                "fps", clip.episode.project.settings_json.get("fps", 24)
            )
            clip_duration = clip.episode.settings_json.get(
                "clip_duration_sec",
                clip.episode.project.settings_json.get("clip_duration_sec", 5),
            )
            audio_rate = clip.episode.settings_json.get(
                "audio_sample_rate",
                clip.episode.project.settings_json.get("audio_sample_rate", 32000),
            )
            add("READY", "resolution", str(resolution))
            add("READY", "duration", f"{clip_duration}s")
            add("READY", "FPS", f"{fps} fps")
            add("READY", "audio sample rate", f"{audio_rate} Hz")
            add("READY", "seed", "Supplied per candidate submission")

        blocked = any(item["status"] in {"BLOCKED", "ERROR"} for item in checks)
        return {
            "clip_id": str(clip.id),
            "ready": not blocked,
            "checks": checks,
        }


class PipelineAdvanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    workflow_profile_id: uuid.UUID | None = None
    seed: int = Field(ge=0, le=2**63 - 1)
    output_prefix: str = Field(min_length=1)
    latent_prefix: str = Field(min_length=1)
    references: tuple[dict[str, Any], ...] = ()
    reference_preset_id: uuid.UUID | None = None
    creative_direction: str = Field(default="", max_length=4000)
    video_context: int | None = Field(default=None, ge=0)
    audio_context: int | None = Field(default=None, ge=0)
    submit_to_comfyui: bool = False
    idempotency_key: str = Field(
        default_factory=lambda: str(uuid.uuid4()), min_length=8, max_length=240
    )


class PipelineStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    episode_id: uuid.UUID
    status: ProductionStatus
    automation_mode: str
    current_clip_id: uuid.UUID | None
    active_candidate_id: uuid.UUID | None
    active_candidate_status: CandidateStatus | None
    human_approval_required: bool
    next_action: str


class QueueItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    render_job_id: uuid.UUID
    candidate_id: uuid.UUID
    episode_id: uuid.UUID
    clip_index: int
    candidate_number: int
    candidate_status: CandidateStatus
    render_status: RenderJobStatus
    progress: float
    error_message: str | None
    paused: bool


class PipelineRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    episode_id: uuid.UUID
    clip_id: uuid.UUID | None
    candidate_id: uuid.UUID | None
    stage: str
    status: str
    automation_mode: str
    last_successful_stage: str | None
    retry_count: int
    error_code: str | None
    error_message: str | None
    idempotency_key: str
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PlanningAttemptEvidenceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: uuid.UUID
    episode_id: uuid.UUID
    clip_id: uuid.UUID | None
    candidate_id: uuid.UUID | None
    stage: str
    status: str
    evidence: dict[str, Any]


class QueueControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    priority: int = Field(default=100, ge=0, le=1000)
    reason: str | None = Field(default=None, max_length=1000)


class PipelineRunEventResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    run_id: uuid.UUID
    sequence: int
    event_type: str
    previous_status: str | None
    next_status: str | None
    payload: dict[str, Any]
    actor_type: str
    actor_id: str | None
    created_at: datetime


def _factory(request: Request) -> sessionmaker[Session]:
    return cast(sessionmaker[Session], request.app.state.session_factory)


def _status(episode: Episode, session: Session | None = None) -> PipelineStatusResponse:
    candidate = None
    active_run: PipelineRun | None = None
    current_clip_id = episode.current_clip_id
    if session is not None:
        active_run = session.scalar(
            select(PipelineRun)
            .where(PipelineRun.episode_id == episode.id, PipelineRun.status == "RUNNING")
            .order_by(PipelineRun.created_at.desc())
        )
        if active_run is not None and not is_pipeline_run_authoritatively_active(active_run, session):
            active_run = None
        with suppress(EpisodeResumeError, ValueError):
            resume = resolve_episode_resume_point(session, episode.id)
            current_clip_id = resume.resume_clip_id
    if current_clip_id is not None:
        current_clip = next((item for item in episode.clips if item.id == current_clip_id), None)
        if current_clip is not None:
            candidate = next(
                (
                    item
                    for item in reversed(current_clip.candidates)
                    if item.status
                    in {
                        CandidateStatus.PREPARED,
                        CandidateStatus.QUEUED,
                        CandidateStatus.GENERATING,
                        CandidateStatus.RENDERED,
                        CandidateStatus.REVIEW_PENDING,
                    }
                ),
                None,
            )
    automation_mode = normalize_automation_mode(
        (episode.settings_json or {}).get("automation_mode", "AUTO")
    )
    if active_run is not None:
        next_action = "RUNNING"
    elif candidate is not None:
        next_action = "WAIT_FOR_HUMAN_REVIEW" if candidate.status is CandidateStatus.REVIEW_PENDING else "RUNNING"
    elif automation_mode == "PAUSED":
        next_action = "RESUME_PRODUCTION"
    else:
        next_action = "GENERATE_NEXT_CLIP"
    computed_status = episode.production_status
    if candidate is None and active_run is None and computed_status is ProductionStatus.REVIEW_PENDING:
        computed_status = ProductionStatus.IDLE
    return PipelineStatusResponse(
        episode_id=episode.id,
        status=computed_status,
        automation_mode=automation_mode,
        current_clip_id=current_clip_id,
        active_candidate_id=candidate.id if candidate else None,
        active_candidate_status=candidate.status if candidate else None,
        human_approval_required=True,
        next_action=next_action,
    )


def _run_response(run: PipelineRun) -> PipelineRunResponse:
    return PipelineRunResponse(
        id=run.id,
        episode_id=run.episode_id,
        clip_id=run.clip_id,
        candidate_id=run.candidate_id,
        stage=run.stage,
        status=run.status,
        automation_mode=run.automation_mode,
        last_successful_stage=run.last_successful_stage,
        retry_count=run.retry_count,
        error_code=run.error_code,
        error_message=run.error_message,
        idempotency_key=run.idempotency_key,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _run_event_response(event: PipelineRunEvent) -> PipelineRunEventResponse:
    return PipelineRunEventResponse(
        id=event.id,
        run_id=event.run_id,
        sequence=event.sequence,
        event_type=event.event_type,
        previous_status=event.previous_status,
        next_status=event.next_status,
        payload=dict(event.payload_json or {}),
        actor_type=event.actor_type,
        actor_id=event.actor_id,
        created_at=event.created_at,
    )


def _append_run_event(
    session: Session,
    run: PipelineRun,
    event_type: str,
    *,
    previous: str | None,
    next_status: str | None,
    payload: dict[str, Any] | None = None,
) -> None:
    sequence = session.query(PipelineRunEvent).filter(PipelineRunEvent.run_id == run.id).count() + 1
    session.add(
        PipelineRunEvent(
            run_id=run.id,
            sequence=sequence,
            event_type=event_type,
            previous_status=previous,
            next_status=next_status,
            payload_json=payload or {},
            actor_type="SYSTEM",
        )
    )


@router.get("/episodes/{episode_id}/status", response_model=PipelineStatusResponse)
def pipeline_status(episode_id: uuid.UUID, request: Request) -> PipelineStatusResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        return _status(episode, session)


@router.get("/episodes/{episode_id}/runs", response_model=list[PipelineRunResponse])
def pipeline_runs(episode_id: uuid.UUID, request: Request) -> list[PipelineRunResponse]:
    with _factory(request)() as session:
        if session.get(Episode, episode_id) is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        runs = session.scalars(
            select(PipelineRun)
            .where(PipelineRun.episode_id == episode_id)
            .order_by(PipelineRun.created_at.desc())
        ).all()
        return [_run_response(run) for run in runs]


@router.get("/runs/{run_id}", response_model=PipelineRunResponse)
def pipeline_run(run_id: uuid.UUID, request: Request) -> PipelineRunResponse:
    with _factory(request)() as session:
        run = session.get(PipelineRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="pipeline run does not exist")
        return _run_response(run)


@router.get("/runs/{run_id}/events", response_model=list[PipelineRunEventResponse])
def pipeline_run_events(run_id: uuid.UUID, request: Request) -> list[PipelineRunEventResponse]:
    with _factory(request)() as session:
        if session.get(PipelineRun, run_id) is None:
            raise HTTPException(status_code=404, detail="pipeline run does not exist")
        events = session.scalars(
            select(PipelineRunEvent)
            .where(PipelineRunEvent.run_id == run_id)
            .order_by(PipelineRunEvent.sequence)
        ).all()
        return [_run_event_response(event) for event in events]


@router.get(
    "/runs/{run_id}/planning-evidence",
    response_model=PlanningAttemptEvidenceResponse,
)
def pipeline_planning_evidence(
    run_id: uuid.UUID, request: Request
) -> PlanningAttemptEvidenceResponse:
    with _factory(request)() as session:
        run = session.get(PipelineRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="pipeline run does not exist")
        return PlanningAttemptEvidenceResponse(
            run_id=run.id,
            episode_id=run.episode_id,
            clip_id=run.clip_id,
            candidate_id=run.candidate_id,
            stage=run.stage,
            status=run.status,
            evidence=dict(run.planning_evidence_json or {}),
        )


@router.get("/queue", response_model=list[QueueItemResponse])
def pipeline_queue(request: Request) -> list[QueueItemResponse]:
    with _factory(request)() as session:
        jobs = session.scalars(
            select(RenderJob)
            .join(RenderJob.candidate)
            .join(Candidate.clip)
            .where(
                RenderJob.status.in_(
                    (
                        RenderJobStatus.QUEUED,
                        RenderJobStatus.SUBMITTED,
                        RenderJobStatus.RUNNING,
                        RenderJobStatus.INTERRUPTED,
                    )
                )
            )
            .order_by(RenderJob.priority, RenderJob.queued_at, RenderJob.created_at)
        ).all()
        return [
            QueueItemResponse(
                render_job_id=job.id,
                candidate_id=job.candidate_id,
                episode_id=job.candidate.clip.episode_id,
                clip_index=job.candidate.clip.clip_index,
                candidate_number=job.candidate.candidate_number,
                candidate_status=job.candidate.status,
                render_status=job.status,
                progress=job.progress,
                error_message=job.error_message,
                paused=job.paused_at is not None,
            )
            for job in jobs
        ]


def _queue_item(job: RenderJob) -> QueueItemResponse:
    return QueueItemResponse(
        render_job_id=job.id,
        candidate_id=job.candidate_id,
        episode_id=job.candidate.clip.episode_id,
        clip_index=job.candidate.clip.clip_index,
        candidate_number=job.candidate.candidate_number,
        candidate_status=job.candidate.status,
        render_status=job.status,
        progress=job.progress,
        error_message=job.error_message,
        paused=job.paused_at is not None,
    )


@router.patch("/render-jobs/{render_job_id}/priority", response_model=QueueItemResponse)
def set_queue_priority(
    render_job_id: uuid.UUID,
    payload: QueueControlRequest,
    request: Request,
) -> QueueItemResponse:
    with _factory(request)() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="render job does not exist")
        if job.status not in {RenderJobStatus.QUEUED, RenderJobStatus.INTERRUPTED}:
            raise HTTPException(status_code=409, detail="only queued jobs can be reprioritized")
        job.priority = payload.priority
        session.commit()
        return _queue_item(job)


@router.post("/render-jobs/{render_job_id}/pause", response_model=QueueItemResponse)
def pause_queue_job(render_job_id: uuid.UUID, request: Request) -> QueueItemResponse:
    with _factory(request)() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="render job does not exist")
        if job.status is not RenderJobStatus.QUEUED:
            raise HTTPException(status_code=409, detail="only queued jobs can be paused")
        job.paused_at = datetime.now(UTC)
        session.commit()
        return _queue_item(job)


@router.post("/render-jobs/{render_job_id}/resume", response_model=QueueItemResponse)
def resume_queue_job(render_job_id: uuid.UUID, request: Request) -> QueueItemResponse:
    with _factory(request)() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="render job does not exist")
        if job.status is not RenderJobStatus.QUEUED or job.paused_at is None:
            raise HTTPException(status_code=409, detail="job is not paused")
        job.paused_at = None
        session.commit()
        return _queue_item(job)


@router.post("/render-jobs/{render_job_id}/cancel", response_model=QueueItemResponse)
async def cancel_queue_job(render_job_id: uuid.UUID, request: Request) -> QueueItemResponse:
    with _factory(request)() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="render job does not exist")
        if job.status not in {
            RenderJobStatus.QUEUED,
            RenderJobStatus.SUBMITTED,
            RenderJobStatus.RUNNING,
        }:
            raise HTTPException(status_code=409, detail="render job cannot be cancelled")
        external_id = job.external_job_id
    if external_id:
        settings = request.app.state.settings
        async with ComfyUIClient(
            settings.comfyui_base_url,
            timeout_sec=settings.comfyui_timeout_sec,
        ) as client:
            try:
                await client.cancel(external_id)
            except ComfyUIError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
    with _factory(request)() as session:
        job = session.get(RenderJob, render_job_id)
        assert job is not None
        if job.status is not RenderJobStatus.CANCEL_REQUESTED:
            assert_render_job_transition(job.status, RenderJobStatus.CANCEL_REQUESTED)
            job.status = RenderJobStatus.CANCEL_REQUESTED
        session.commit()
        return _queue_item(job)


@router.post("/render-jobs/{render_job_id}/quarantine", response_model=QueueItemResponse)
def quarantine_queue_job(
    render_job_id: uuid.UUID,
    payload: QueueControlRequest,
    request: Request,
) -> QueueItemResponse:
    with _factory(request)() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="render job does not exist")
        job.quarantined_at = datetime.now(UTC)
        job.quarantine_reason = payload.reason or "manually quarantined"
        job.paused_at = datetime.now(UTC)
        session.commit()
        return _queue_item(job)


@router.post("/episodes/{episode_id}/pause", response_model=PipelineStatusResponse)
def pause_pipeline(episode_id: uuid.UUID, request: Request) -> PipelineStatusResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        episode.production_status = ProductionStatus.PAUSED
        session.commit()
        session.refresh(episode)
        return _status(episode, session)


@router.post("/episodes/{episode_id}/resume", response_model=PipelineStatusResponse)
def resume_pipeline(episode_id: uuid.UUID, request: Request) -> PipelineStatusResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        if episode.production_status is not ProductionStatus.PAUSED:
            raise HTTPException(status_code=409, detail="episode is not paused")
        episode.production_status = ProductionStatus.IDLE
        session.commit()
        session.refresh(episode)
        return _status(episode, session)


@router.post("/episodes/{episode_id}/advance", status_code=status.HTTP_202_ACCEPTED)
async def advance_pipeline(
    episode_id: uuid.UUID, payload: PipelineAdvanceRequest, request: Request
) -> dict[str, Any]:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        if episode.production_status is ProductionStatus.PAUSED:
            raise HTTPException(status_code=409, detail="episode is paused")
        existing = session.scalar(
            select(PipelineRun).where(PipelineRun.idempotency_key == payload.idempotency_key)
        )
        if existing is not None:
            return {
                "run_id": str(existing.id),
                "episode_id": str(episode_id),
                "candidate_id": str(existing.candidate_id) if existing.candidate_id else None,
                "submitted": existing.status in {"SUBMITTED", "GENERATING"},
                "human_approval_required": True,
                "idempotent_replay": True,
            }
        run = PipelineRun(
            episode_id=episode_id,
            stage="PLANNING",
            status="RUNNING",
            automation_mode=normalize_automation_mode(
                (episode.settings_json or {}).get("automation_mode", "AUTO")
            ),
            idempotency_key=payload.idempotency_key,
            started_at=datetime.now(UTC),
        )
        session.add(run)
        session.flush()
        _append_run_event(session, run, "RUN_STARTED", previous=None, next_status="RUNNING")
        episode.production_status = ProductionStatus.PLANNING
        session.commit()
        run_id = run.id

    # LF2-R4T-F15-B: production-feasibility preflight, computed BEFORE the
    # LLM runtime switch below -- reuses story/feasibility.py's report
    # (itself an unmodified wrapper over EpisodeRuntimeAllocator) verbatim.
    # This is visibility evidence for FEASIBLE/FEASIBLE_TIGHT/
    # CURRENT_BEAT_EXTENSION_CONSTRAINED (never blocking); only
    # HARD_INFEASIBLE -- proven, by the report itself, semantically identical
    # to "the authored schedule cannot fit even with zero pending expansion"
    # -- may fail fast here, before any Planner/LLM cost is spent.
    with _factory(request)() as preflight_session:
        preflight_episode = preflight_session.get(Episode, episode_id)
        assert preflight_episode is not None
        preflight_evidence = build_preflight_evidence(
            preflight_session,
            preflight_episode,
            pipeline_run_id=run_id,
            settings=getattr(request.app.state, "settings", None),
        )
    with _factory(request)() as evidence_session:
        preflight_run = evidence_session.get(PipelineRun, run_id)
        assert preflight_run is not None
        preflight_run.planning_evidence_json = merge_preflight_evidence_into(
            preflight_run.planning_evidence_json, preflight_evidence
        )
        _append_run_event(
            evidence_session,
            preflight_run,
            "PRODUCTION_FEASIBILITY_PREFLIGHT_RECORDED",
            previous=preflight_run.status,
            next_status=preflight_run.status,
            payload={
                "operator_status": preflight_evidence["operator_status"],
                "feasibility_status": preflight_evidence["feasibility_status"],
                "feasibility_semantic_sha256": preflight_evidence["feasibility_semantic_sha256"],
            },
        )
        if preflight_evidence["operator_status"] == DETERMINISTICALLY_INFEASIBLE:
            # Finalize this attempt into a coherent, terminal, non-dangling
            # state -- never left RUNNING/PLANNING. PAUSED reuses the
            # existing pause/resume vocabulary this route already honors
            # (see the PAUSED check at the top of this function) rather than
            # inventing a new status, and correctly requires an explicit
            # POST /episodes/{id}/resume before any future /advance retry --
            # appropriate, since nothing about this Episode's runtime
            # schedule has changed yet.
            preflight_run.status = "BLOCKED"
            preflight_run.stage = "PRODUCTION_FEASIBILITY_PREFLIGHT_BLOCKED"
            preflight_run.last_successful_stage = "PRODUCTION_FEASIBILITY_PREFLIGHT"
            preflight_run.completed_at = datetime.now(UTC)
            preflight_episode_for_pause = evidence_session.get(Episode, episode_id)
            assert preflight_episode_for_pause is not None
            preflight_episode_for_pause.production_status = ProductionStatus.PAUSED
            evidence_session.commit()
            # Raised BEFORE the try/except below (which normalizes
            # auto_prepare_next_candidate's own planner/render failures into
            # this PipelineRun) -- this is deliberate: a deterministic
            # production-constraint stop must never be classified through
            # that planner-failure-taxonomy path (it is not a
            # PLANNING_SOFTWARE/EXECUTION_INFRASTRUCTURE/H3_MODEL_ADHERENCE
            # failure), and structured detail here is machine-readable, not
            # a string a caller must substring-match.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error_code": "PRODUCTION_FEASIBILITY_DETERMINISTICALLY_INFEASIBLE",
                    "operator_status": DETERMINISTICALLY_INFEASIBLE,
                    "feasibility_status": preflight_evidence["feasibility_status"],
                    "reasons": preflight_evidence["reasons"],
                    "feasibility_semantic_sha256": preflight_evidence["feasibility_semantic_sha256"],
                    "human_action_required": True,
                    "run_id": str(run_id),
                    "episode_id": str(episode_id),
                },
            )
        evidence_session.commit()

    try:
        runtime_service = getattr(request.app.state, "runtime_service", None)
        if runtime_service is not None:
            await runtime_service.switch(RuntimeMode.LLM)
        prepared = await auto_prepare_next_candidate(
            episode_id,
            AutoPrepareNextRequest(
                workflow_profile_id=payload.workflow_profile_id,
                seed=payload.seed,
                output_prefix=payload.output_prefix,
                latent_prefix=payload.latent_prefix,
                references=payload.references,
                reference_preset_id=payload.reference_preset_id,
                creative_direction=payload.creative_direction,
                video_context=payload.video_context,
                audio_context=payload.audio_context,
            ),
            request,
        )
        submitted = False
        if payload.submit_to_comfyui:
            runtime_service = getattr(request.app.state, "runtime_service", None)
            if runtime_service is not None:
                await runtime_service.switch(RuntimeMode.RENDER)
            settings = request.app.state.settings
            async with ComfyUIClient(
                settings.comfyui_base_url,
                timeout_sec=settings.comfyui_timeout_sec,
            ) as client:
                with _factory(request)() as session:
                    queue_prepared_candidate_generation(session, prepared.candidate_id)
                    restored = restore_prepared_candidate_generation(session, prepared.candidate_id)
                    await submit_prepared_candidate_generation(
                        session, client, restored,
                        comfyui_root=settings.resolved_h3_compatibility_root,
                    )
                    submitted = True
        with _factory(request)() as session:
            episode = session.get(Episode, episode_id)
            persisted_run = session.scalar(
                select(PipelineRun).where(PipelineRun.idempotency_key == payload.idempotency_key)
            )
            assert episode is not None
            assert persisted_run is not None
            persisted_run.candidate_id = prepared.candidate_id
            persisted_run.clip_id = prepared.clip_id
            persisted_run.stage = "SUBMITTED" if submitted else "PREPARED"
            persisted_run.status = "RUNNING"
            persisted_run.last_successful_stage = persisted_run.stage
            _append_run_event(
                session,
                persisted_run,
                "CANDIDATE_PREPARED",
                previous="RUNNING",
                next_status=persisted_run.stage,
                payload={
                    "candidate_id": str(prepared.candidate_id),
                    "submitted": submitted,
                },
            )
            episode.production_status = (
                ProductionStatus.QUEUED if submitted else ProductionStatus.READY_TO_RENDER
            )
            session.commit()
        return {
            "episode_id": str(episode_id),
            "run_id": str(persisted_run.id),
            "candidate_id": str(prepared.candidate_id),
            "render_job_id": str(prepared.render_job_id),
            "submitted": submitted,
            "human_approval_required": True,
        }
    except Exception as exc:
        # auto_prepare_next_candidate reports planning/repair failures as an
        # HTTPException.  The previous narrow catch only persisted render and
        # ComfyUI errors, leaving a failed LLM request stuck forever as a
        # RUNNING/PLANNING PipelineRun.  Normalize every failure into the
        # durable run record before re-raising the original HTTP error.
        detail = exc.detail if isinstance(exc, HTTPException) else None
        if isinstance(detail, dict):
            failure_stage = str(detail.get("stage") or "FAILED")
            failure_code = str(detail.get("error_code") or type(exc).__name__)
            failure_message = str(detail.get("message") or str(exc))[:1000]
            evidence_value = detail.get("planning_evidence")
            failure_evidence: dict[str, Any] = (
                evidence_value if isinstance(evidence_value, dict) else {}
            )
            response_status = exc.status_code
        else:
            failure_stage = "FAILED"
            failure_code = type(exc).__name__
            failure_message = str(exc)[:1000]
            failure_evidence = {}
            response_status = status.HTTP_409_CONFLICT
        with _factory(request)() as session:
            episode = session.get(Episode, episode_id)
            failed_run = session.scalar(
                select(PipelineRun).where(PipelineRun.idempotency_key == payload.idempotency_key)
            )
            if episode is not None:
                episode.production_status = ProductionStatus.ERROR
            if failed_run is not None:
                failed_run.status = "FAILED"
                failed_run.stage = failure_stage
                failed_run.error_code = failure_code
                failed_run.error_message = failure_message
                # LF2-R4T-F15-B: merge, never wholesale-replace --
                # planning_evidence_json may already carry this attempt's
                # production_feasibility_preflight evidence (recorded before
                # the LLM switch, above); a bare reassignment here would
                # silently drop it on every ordinary planner/render failure.
                new_evidence = dict(failure_evidence) if isinstance(failure_evidence, dict) else {}
                preserved = dict(failed_run.planning_evidence_json or {})
                preserved.update(new_evidence)
                failed_run.planning_evidence_json = preserved
                failed_run.completed_at = datetime.now(UTC)
                _append_run_event(
                    session,
                    failed_run,
                    "RUN_FAILED",
                    previous="RUNNING",
                    next_status="FAILED",
                    payload={
                        "stage": failure_stage,
                        "error_code": failure_code,
                        "error": failure_message[:300],
                    },
                )
                session.commit()
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(status_code=response_status, detail=failure_message) from exc


class ReadinessStorySection(BaseModel):
    episode_profile_ready: bool
    bible_status: str
    confirmed_hierarchy_status: str
    current_act: str | None = None
    current_scene: str | None = None
    current_beat: str | None = None
    next_story_objective: str | None = None
    state: str = "MISSING"
    acts_count: int = 0
    scenes_count: int = 0
    beats_count: int = 0
    act_title: str | None = None
    scene_title: str | None = None
    beat_title: str | None = None
    beat_objective: str | None = None
    details: list[str] = []


class ReadinessReferencesSection(BaseModel):
    effective_reference_preset: str | None = None
    readiness: str
    binding_readiness: str
    state: str = "MISSING"
    preset_references_count: int = 0
    missing_characters: list[str] = []
    missing_voices: list[str] = []
    details: list[str] = []


class ReadinessWorkflowSection(BaseModel):
    workflow_set_key: str | None = None
    next_role: str | None = None
    resolved_profile: str | None = None
    video_context: str | None = None
    audio_context: str | None = None
    state: str = "MISSING"
    start_workflow_checksum: str | None = None
    continue_workflow_checksum: str | None = None
    details: list[str] = []


class ReadinessContinuitySection(BaseModel):
    previous_approved_canonical_candidate: str | None = None
    canonical_latent_availability: str
    continuation_snapshot_readiness: str
    state: str = "MISSING"
    last_canonical_clip_index: int = 0
    last_canonical_candidate_id: str | None = None
    continuation_snapshot_available: bool = False
    needs_continuation_resolve: bool = False
    details: list[str] = []


class ReadinessServicesSection(BaseModel):
    local_llm_status: str
    comfyui_status: str
    resource_manager_state: str
    state: str = "PASS"
    comfyui_online: bool | None = None
    local_llm_online: bool | None = None
    details: list[str] = []


class ProductionReadinessConsoleResponse(BaseModel):
    project_id: str
    episode_id: str
    title: str = "Production Console"
    story: ReadinessStorySection
    references: ReadinessReferencesSection
    workflow: ReadinessWorkflowSection
    continuity: ReadinessContinuitySection
    services: ReadinessServicesSection
    next_clip_number: int
    accepted_runtime: float
    remaining_runtime: float
    automation_mode: str
    readiness_state: Literal["READY_TO_PRODUCE", "BLOCKED"]
    blocking_items: list[str]
    recommended_actions: list[str]
    production: dict[str, Any] = {}
    context: dict[str, Any] = {}


@router.get(
    "/episodes/{episode_id}/production-readiness-console",
    response_model=ProductionReadinessConsoleResponse,
)
def get_production_readiness_console(
    episode_id: uuid.UUID,
    request: Request,
) -> ProductionReadinessConsoleResponse:
    runtime_payload: dict[str, Any] = {}
    runtime_service = getattr(request.app.state, "runtime_service", None)
    if runtime_service is not None:
        try:
            runtime = asyncio.run(runtime_service.status())
            runtime_payload = {
                "llm_available": runtime.llm_available,
                "comfyui_available": runtime.comfyui_available,
                "runtime_status": runtime,
                "mode": runtime.mode.value,
                "switching": runtime.switching,
                "state": runtime.state,
                "owner": runtime.owner,
                "llm_ownership": runtime.llm_ownership,
                "comfyui_ownership": runtime.comfyui_ownership,
            }
        except Exception:
            runtime_payload = {}
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")

        project = episode.project

        # 1. story
        has_bible = bool(episode.bible_json)
        bible_status = "PASS" if has_bible else "MISSING"

        # 尋找當前節點進度
        from h3_studio.story.progress import resolve_story_progress

        try:
            progress = resolve_story_progress(
                episode,
                runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
            )
            act_title = None
            scene_title = None
            beat_title = None
            beat_objective = None
            for act in episode.acts:
                if str(act.id) == progress.act_id:
                    act_title = act.title
                    for s in act.scenes:
                        if str(s.id) == progress.scene_id:
                            scene_title = s.title
                            for b in s.beats:
                                if str(b.id) == progress.beat_id:
                                    beat_title = b.title
                                    beat_objective = b.title
            hierarchy_status = "PASS" if len(episode.acts) > 0 else "MISSING"
        except Exception:
            hierarchy_status = "MISSING"
            act_title = scene_title = beat_title = beat_objective = None

        story = ReadinessStorySection(
            episode_profile_ready=bool(episode.title and episode.target_runtime_sec > 0),
            bible_status=bible_status,
            confirmed_hierarchy_status=hierarchy_status,
            current_act=act_title,
            current_scene=scene_title,
            current_beat=beat_title,
            next_story_objective=beat_objective,
            state="PASS" if hierarchy_status == "PASS" and has_bible else "MISSING",
            acts_count=len(episode.acts),
            scenes_count=sum(len(act.scenes) for act in episode.acts),
            beats_count=sum(len(scene.beats) for act in episode.acts for scene in act.scenes),
            act_title=act_title,
            scene_title=scene_title,
            beat_title=beat_title,
            beat_objective=beat_objective,
            details=[
                f"{len(episode.acts)} acts, "
                f"{sum(len(act.scenes) for act in episode.acts)} scenes, "
                f"{sum(len(scene.beats) for act in episode.acts for scene in act.scenes)} beats",
                *(
                    ["Episode Bible is ready for planning."]
                    if has_bible
                    else ["Episode Bible needs to be completed."]
                ),
            ],
        )

        # 2. references
        from h3_studio.production.reference_authority import resolve_effective_reference_preset

        preset_id = None
        preset_name = None
        try:
            preset = resolve_effective_reference_preset(session, episode.project_id)
            if preset:
                preset_id = str(preset.id)
                preset_name = preset.display_name
        except Exception:
            pass

        ref_status = "PASS" if preset_id else "MISSING"
        references = ReadinessReferencesSection(
            effective_reference_preset=preset_name,
            readiness=ref_status,
            binding_readiness=ref_status,
            state=ref_status,
            details=(
                ["No active production ReferencePreset is selected."]
                if not preset_id
                else ["Effective ReferencePreset resolved."]
            ),
        )

        # 3. workflow
        profiles = tuple(session.scalars(select(WorkflowProfile)).all())
        eff = resolve_effective_settings(project, episode, profiles)
        workflow_set_key = None
        for val in eff.values:
            if val.key == "workflow_set_key":
                workflow_set_key = str(val.value) if val.value else None

        next_role = "START" if episode.last_canonical_clip_id is None else None
        video_context = None
        audio_context = None
        resume_profile = "h3_start_voicelock" if episode.last_canonical_clip_id is None else None
        if episode.last_canonical_clip_id is None:
            video_context = "N/A"
            audio_context = "N/A"
        try:
            from h3_studio.production.next_target import resolve_next_production_target

            target = resolve_next_production_target(
                session,
                episode_id,
                runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
            )
            next_role = target.role.value if target.role else None
            resume_profile = (
                target.selection.profile.key
                if target.selection and target.selection.profile
                else None
            )
            vc = None
            ac = None
            if target.selection and target.selection.profile:
                profile_key = target.selection.profile.key
                parts = profile_key.split("_")
                if len(parts) >= 2 and parts[-1].isdigit() and parts[-2].isdigit():
                    vc = int(parts[-2])
                    ac = int(parts[-1])
            video_context = str(vc) if vc is not None else "N/A"
            audio_context = str(ac) if ac is not None else "N/A"
        except EpisodeResumeError:
            if episode.last_canonical_clip_id is None:
                next_role = "START"
                resume_profile = "h3_start_voicelock"
                video_context = "N/A"
                audio_context = "N/A"

        workflow = ReadinessWorkflowSection(
            workflow_set_key=workflow_set_key,
            next_role=next_role,
            resolved_profile=resume_profile,
            video_context=video_context,
            audio_context=audio_context,
            state="PASS" if workflow_set_key and next_role else "MISSING",
            details=(
                ["Workflow role is resolved by the backend per Candidate."]
                if next_role
                else ["Workflow role is not currently resolvable."]
            ),
        )

        # 4. continuity
        all_accepted = [item for item in episode.clips if item.status.value == "ACCEPTED"]
        prev_cand = None
        prev_latent = "MISSING"
        snapshot_ready = "MISSING"

        # 根據 NextProductionTarget 判斷是否在 START 模式
        is_start = False
        try:
            from h3_studio.production.next_target import resolve_next_production_target

            target = resolve_next_production_target(
                session,
                episode_id,
                runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
            )
            if target.role.value == "START":
                is_start = True
        except EpisodeResumeError:
            pass

        if episode.last_canonical_clip:
            prev_cand = str(episode.last_canonical_clip.canonical_candidate_id)
            if episode.last_canonical_clip.actual_ending_state_json:
                snapshot_ready = "PASS"
                prev_latent = "PASS"
            else:
                snapshot_ready = "MISSING"
                prev_latent = "MISSING"
        else:
            if is_start:
                prev_latent = "PASS"
                snapshot_ready = "PASS"
            else:
                prev_latent = "MISSING"
                snapshot_ready = "MISSING"

        continuity = ReadinessContinuitySection(
            previous_approved_canonical_candidate=prev_cand,
            canonical_latent_availability=prev_latent,
            continuation_snapshot_readiness=snapshot_ready,
            state="PASS" if prev_latent == "PASS" else "MISSING",
            last_canonical_clip_index=max((item.clip_index for item in all_accepted), default=0),
            last_canonical_candidate_id=prev_cand,
            continuation_snapshot_available=snapshot_ready == "PASS",
            needs_continuation_resolve=snapshot_ready == "MISSING" and not is_start,
            details=(
                ["No previous canonical is required for START."]
                if is_start
                else ["Approved canonical continuation source is required."]
            ),
        )

        # 5. services
        llm_avail = runtime_payload.get("llm_available")
        comfyui_avail = runtime_payload.get("comfyui_available")

        def health_label(value: Any) -> str:
            if value is True:
                return "READY"
            if value is False:
                return "OFFLINE"
            return "UNKNOWN"

        services = ReadinessServicesSection(
            local_llm_status=health_label(llm_avail),
            comfyui_status=health_label(comfyui_avail),
            resource_manager_state="PASS",
            state="READY" if comfyui_avail is True else "BLOCKED",
            comfyui_online=bool(comfyui_avail) if comfyui_avail is not None else False,
            local_llm_online=bool(llm_avail) if llm_avail is not None else False,
            details=["Runtime service health is resolved by the shared runtime service."],
        )

        # 6. production
        def _duration(c: Any) -> float:
            cand = c.canonical_candidate
            meta = cand.output_metadata_json if cand else {}
            return float(meta.get("media_duration_sec", 0.0) or 0.0)

        accepted_runtime = sum(_duration(item) for item in all_accepted)

        blocking_items = []
        if not story.episode_profile_ready:
            blocking_items.append("Story Profile not configured")
        if story.confirmed_hierarchy_status == "MISSING":
            blocking_items.append("Story plan outline empty")
        if not preset_id:
            blocking_items.append("ReferencePreset not selected")
        if not workflow_set_key:
            blocking_items.append("Workflow Set not configured")
        if snapshot_ready == "MISSING" and not is_start:
            blocking_items.append("Continuation snapshot missing for Clip 1")

        readiness_state = "BLOCKED" if blocking_items else "READY_TO_PRODUCE"
        recommended_actions = []
        if (
            "Story Profile not configured" in blocking_items
            or "Story plan outline empty" in blocking_items
        ):
            recommended_actions.append("Open Story")
        if "ReferencePreset not selected" in blocking_items:
            recommended_actions.append("Open References")
        if "Workflow Set not configured" in blocking_items:
            recommended_actions.append("Open Settings")
        if "Continuation snapshot missing for Clip 1" in blocking_items:
            recommended_actions.append("Resolve Continuation State")

        next_clip_idx = len(all_accepted) + 1
        production = {
            "state": "PASS" if not blocking_items else "BLOCKED",
            "completed_runtime_sec": accepted_runtime,
            "target_runtime_sec": float(episode.target_runtime_sec),
            "remaining_runtime_sec": max(episode.target_runtime_sec - accepted_runtime, 0),
            "active_candidates_count": sum(
                1
                for clip in episode.clips
                for candidate in clip.candidates
                if candidate.status.value == "RENDERING"
            ),
            "details": (
                ["No accepted Clips yet."]
                if not all_accepted
                else [f"{len(all_accepted)} accepted Clip(s)."]
            ),
        }
        context = build_production_context(
            session,
            episode_id,
            runtime=runtime_payload,
            application_settings=request.app.state.settings,
        )
        context_blockers = [
            item["message"]
            for item in context["preflight"]["checks"]
            if item["status"] in {"BLOCKED", "ERROR"}
        ]
        blocking_items = list(dict.fromkeys([*blocking_items, *context_blockers]))
        readiness_state = "BLOCKED" if blocking_items else "READY_TO_PRODUCE"
        service_checks = {
            item["domain"]: item
            for item in context["preflight"]["checks"]
            if item["domain"] in {"Local LLM", "ComfyUI", "Resources"}
        }
        services = services.model_copy(
            update={
                "local_llm_status": (
                    "NOT_REQUIRED"
                    if service_checks.get("Local LLM", {}).get("code")
                    == "LLM_AVAILABLE_NOT_REQUIRED"
                    else health_label(llm_avail)
                ),
                "comfyui_status": health_label(comfyui_avail),
                "state": "READY"
                if not any(
                    item.get("status") in {"BLOCKED", "ERROR"} for item in service_checks.values()
                )
                else "BLOCKED",
                "details": [item["message"] for item in service_checks.values()],
            }
        )
        context_workflow = context["workflow_set"]
        context_profile = context["resolved_profile"]
        context_preflight = context["preflight"]
        workflow = workflow.model_copy(
            update={
                "workflow_set_key": context_workflow["key"],
                "next_role": context["workflow_role"],
                "resolved_profile": context_profile["key"],
                "video_context": "N/A"
                if context["video_context"] is None
                else str(context["video_context"]),
                "audio_context": "N/A"
                if context["audio_context"] is None
                else str(context["audio_context"]),
                "state": "PASS" if context_workflow["key"] else "MISSING",
            }
        )
        references = references.model_copy(
            update={
                "effective_reference_preset": context["reference_preset"]["display_name"],
                "state": "PASS" if context["reference_preset"]["id"] else "MISSING",
                "readiness": context["reference_preset"]["status"],
                "binding_readiness": context["reference_preset"]["status"],
                "preset_references_count": (
                    len(context["reference_preset"].get("members", []))
                    if context["reference_preset"]["id"]
                    else 0
                ),
            }
        )
        readiness_state = "READY_TO_PRODUCE" if context_preflight["ready"] else "BLOCKED"
        blocking_items = [
            item["message"] for item in context_preflight["checks"] if item["status"] == "BLOCKED"
        ]
        return ProductionReadinessConsoleResponse(
            project_id=str(episode.project_id),
            episode_id=str(episode_id),
            title=episode.title,
            story=story,
            references=references,
            workflow=workflow,
            continuity=continuity,
            services=services,
            next_clip_number=next_clip_idx,
            accepted_runtime=accepted_runtime,
            remaining_runtime=max(episode.target_runtime_sec - accepted_runtime, 0),
            automation_mode=normalize_automation_mode(
                episode.settings_json.get("automation_mode", "AUTO")
            ),
            readiness_state=readiness_state,
            blocking_items=blocking_items,
            recommended_actions=recommended_actions,
            production=production,
            context=context,
        )
