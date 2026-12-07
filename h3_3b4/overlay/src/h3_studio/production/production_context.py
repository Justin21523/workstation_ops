"""Single backend-owned production context for the operator console."""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.core.config import resolve_runtime_first_enabled
from h3_studio.db.models import Candidate, Clip, Episode, PipelineRun, ProductionCommand, RenderJob
from h3_studio.domain.enums import CandidateStatus, ClipStatus, ProductionStatus, RenderJobStatus
from h3_studio.domain.settings import resolve_effective_settings
from h3_studio.production.command_authority import (
    is_command_recovery_authoritative,
    resolve_command_target_clip_index,
)
from h3_studio.production.episode_resume import EpisodeResumeError
from h3_studio.production.next_target import resolve_next_production_target
from h3_studio.production.pipeline_authority import is_pipeline_run_authoritatively_active
from h3_studio.production.reference_authority import (
    ReferenceAuthorityError,
    reference_preset_snapshot,
    resolve_reference_preset_source,
    validate_reference_preset,
)
from h3_studio.production.stages import utcnow
from h3_studio.production.workflow_selection import (
    WorkflowSelectionError,
)
from h3_studio.story.progress import resolve_story_progress
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles


def _candidate_output_targets(candidate: Candidate) -> dict[str, Any]:
    """Read the immutable output target metadata from a prepared workflow.

    Candidate preparation is allowed to create only candidate-scoped output
    prefixes.  Canonical paths are created later by the approval service.
    Older snapshots did not persist the prefix separately, so the resolver
    also reads the output nodes from the immutable API prompt for compatibility.
    """
    snapshot = candidate.workflow_snapshot_json or {}
    metadata = snapshot.get("metadata") if isinstance(snapshot, dict) else {}
    prompt = snapshot.get("api_prompt") if isinstance(snapshot, dict) else {}
    metadata = metadata if isinstance(metadata, dict) else {}
    prompt = prompt if isinstance(prompt, dict) else {}
    targets: dict[str, Any] = {}
    for kind, node_id in (("video", "video"), ("latent", "latent")):
        explicit = metadata.get(f"{kind}_output_target")
        output_node = (metadata.get("output_nodes") or {}).get(node_id)
        node = prompt.get(str(output_node)) if output_node is not None else None
        inputs = node.get("inputs") if isinstance(node, dict) else None
        prefix = explicit
        if prefix is None and isinstance(inputs, dict):
            prefix = inputs.get("filename_prefix")
        value = str(prefix) if prefix is not None else None
        targets[kind] = {
            "prefix": value,
            "namespace": (
                "CANDIDATE" if value and "canonical" not in value.lower() else "CANONICAL"
            ),
            "valid": bool(value) and "canonical" not in (value or "").lower(),
        }
    return targets


def _candidate_reference_staging(
    candidate: Candidate,
    application_settings: Any | None,
) -> dict[str, Any]:
    """Perform the non-mutating reference staging check for a Candidate."""
    snapshot = candidate.workflow_snapshot_json or {}
    metadata = snapshot.get("metadata") if isinstance(snapshot, dict) else {}
    metadata = metadata if isinstance(metadata, dict) else {}
    references = metadata.get("reference_snapshot")
    references = references if isinstance(references, list) else []
    input_root = getattr(application_settings, "comfyui_input_root", None)
    missing: list[dict[str, Any]] = []
    staged = 0
    for item in references:
        if not isinstance(item, dict):
            continue
        relative = item.get("input_path") or item.get("managed_path")
        if not isinstance(relative, str) or not relative:
            missing.append({"slot": item.get("slot_index"), "reason": "reference path is missing"})
            continue
        # Reference paths are persisted as POSIX-relative managed paths.  Keep
        # this check strictly read-only and reject traversal before resolving.
        parts = relative.split("/")
        safe = input_root and all(part not in {"", ".", ".."} for part in parts)
        root = Path(input_root) if input_root else None
        path = root / Path(*parts) if safe and root is not None else None
        if path is not None and path.is_file():
            expected = item.get("checksum")
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if expected and actual != expected:
                missing.append(
                    {
                        "slot_kind": item.get("slot_kind"),
                        "slot_index": item.get("slot_index"),
                        "reference_id": item.get("reference_id"),
                        "input_path": relative,
                        "reason": "staged reference checksum does not match the immutable snapshot",
                    }
                )
            else:
                staged += 1
        else:
            missing.append(
                {
                    "slot_kind": item.get("slot_kind"),
                    "slot_index": item.get("slot_index"),
                    "reference_id": item.get("reference_id"),
                    "input_path": relative,
                    "reason": "reference is not staged in the configured ComfyUI input root",
                }
            )
    return {
        "required": len(references),
        "staged": staged,
        "missing": missing,
        "ready": not missing,
        "input_root_configured": input_root is not None,
        "mutation_performed": False,
    }


def build_candidate_render_preflight(
    candidate: Candidate,
    *,
    application_settings: Any | None,
    runtime: dict[str, Any],
    active_render_jobs: int = 0,
) -> dict[str, Any]:
    """Resolve the single render gate used by UI and explicit render action."""
    checks: list[dict[str, Any]] = []

    def add(status: str, code: str, label: str, detail: str, action: str | None = None) -> None:
        checks.append(
            {
                "status": status,
                "code": code,
                "domain": "Render",
                "label": label,
                "detail": detail,
                "message": detail,
                "action": action,
                "action_target": action,
            }
        )

    if candidate.status is CandidateStatus.PREPARED and candidate.superseded_at is None:
        add("READY", "CANDIDATE_PREPARED", "Candidate", "Candidate is prepared and immutable.")
    else:
        add(
            "BLOCKED",
            "CANDIDATE_NOT_PREPARED",
            "Candidate",
            "Only a PREPARED Candidate can be rendered.",
            "/production",
        )

    # A prepared Candidate is renderable only when the immutable backend
    # contract that created it is present and explicitly ready.  Recomputing
    # individual checks here would allow the UI/read model and the worker to
    # disagree about authority.
    contract = candidate.production_contract_snapshot_json
    contract_ready = (
        isinstance(contract, dict)
        and contract.get("ready_to_render") is True
        and not any(
            isinstance(item, dict) and item.get("status") == "BLOCK"
            for item in (contract.get("checks") or [])
        )
    )
    if contract_ready:
        add(
            "READY",
            "PRODUCTION_CONTRACT_READY",
            "Production contract",
            "The immutable backend production contract passed all critical checks.",
        )
    else:
        add(
            "BLOCKED",
            "PRODUCTION_CONTRACT_REQUIRED",
            "Production contract",
            "Candidate has no immutable READY_TO_RENDER production contract.",
            "/production",
        )

    clip = candidate.clip
    if not all((clip.act_id, clip.scene_id, clip.beat_id)):
        add(
            "BLOCKED",
            "STORY_POSITION_UNRESOLVED",
            "Story position",
            "A new Candidate must have authoritative Act, Scene and Beat IDs before render.",
            "/story",
        )

    snapshot_metadata = candidate.workflow_snapshot_json.get("metadata", {})
    offline_validation = (
        snapshot_metadata.get("offline_injector_validation")
        if isinstance(snapshot_metadata, dict)
        else None
    )
    if isinstance(offline_validation, dict) and offline_validation.get("valid") is True:
        add(
            "READY",
            "OFFLINE_INJECTOR_VALID",
            "Offline injector",
            "Runtime API prompt passed offline validation.",
        )
    else:
        add(
            "BLOCKED",
            "OFFLINE_INJECTOR_REQUIRED",
            "Offline injector",
            "The exact Candidate API prompt has not passed offline ComfyUI validation.",
            "/production",
        )

    job = max(candidate.render_jobs, key=lambda item: item.attempt_number, default=None)
    if (
        job is not None
        and job.status is RenderJobStatus.CREATED
        and job.render_authorized_at is None
    ):
        add(
            "READY",
            "RENDER_NOT_AUTHORIZED",
            "Render authorization",
            "Render has not been authorized yet.",
        )
    else:
        add(
            "BLOCKED",
            "RENDER_JOB_NOT_AVAILABLE",
            "Render authorization",
            "Candidate does not have an unauthorized CREATED RenderJob.",
            "/production",
        )

    targets = _candidate_output_targets(candidate)
    for kind in ("video", "latent"):
        target = targets[kind]
        if target["valid"]:
            add(
                "READY",
                f"CANDIDATE_{kind.upper()}_TARGET",
                f"Candidate {kind} target",
                "Target is in the Candidate namespace.",
            )
        else:
            add(
                "BLOCKED",
                f"{kind.upper()}_TARGET_INVALID",
                f"Candidate {kind} target",
                "Output target is missing or points at canonical storage.",
                "/settings",
            )

    staging = _candidate_reference_staging(candidate, application_settings)
    if staging["ready"]:
        add(
            "READY",
            "REFERENCE_STAGING_READY",
            "Reference staging",
            f"{staging['staged']} required reference(s) are staged.",
        )
    else:
        add(
            "BLOCKED",
            "REFERENCE_STAGING_REQUIRED",
            "Reference staging",
            f"{len(staging['missing'])} required reference(s) are not staged for ComfyUI.",
            "/references",
        )

    voice_authority = (
        snapshot_metadata.get("voice_authority")
        if isinstance(snapshot_metadata, dict)
        else None
    )
    if isinstance(voice_authority, dict) and voice_authority.get("valid") is True:
        add(
            "READY",
            "VOICE_AUTHORITY_VERIFIED",
            "Voice authority",
            "Primary voice references match the immutable snapshot and API prompt.",
        )
    else:
        add(
            "BLOCKED",
            "VOICE_AUTHORITY_REQUIRED",
            "Voice authority",
            "Candidate voice bindings do not have immutable API prompt evidence.",
            "/references",
        )

    runtime_geometry = (
        snapshot_metadata.get("runtime_geometry")
        if isinstance(snapshot_metadata, dict)
        else None
    )
    if isinstance(runtime_geometry, dict) and runtime_geometry.get("effective_new_duration_sec"):
        add(
            "READY",
            "WORKFLOW_RUNTIME_GEOMETRY_VERIFIED",
            "Runtime geometry",
            "FPS, output frames and effective duration come from the validated workflow graph.",
        )
    else:
        add(
            "BLOCKED",
            "WORKFLOW_RUNTIME_GEOMETRY_REQUIRED",
            "Runtime geometry",
            "Candidate has no validated workflow duration/overlap evidence.",
            "/production",
        )

    if runtime.get("comfyui_available") is True:
        add("READY", "COMFYUI_READY", "ComfyUI", "ComfyUI is reachable.")
    else:
        add(
            "BLOCKED",
            "COMFYUI_OFFLINE",
            "ComfyUI",
            "ComfyUI must be reachable before rendering.",
            "/settings",
        )

    if active_render_jobs:
        add(
            "BLOCKED",
            "RENDER_JOB_CONFLICT",
            "Render queue",
            f"{active_render_jobs} active RenderJob(s) must finish first.",
            "/production",
        )
    else:
        add("READY", "RENDER_QUEUE_READY", "Render queue", "No conflicting RenderJob is active.")

    blockers = [item for item in checks if item["status"] in {"BLOCKED", "ERROR"}]
    return {
        "state": "READY" if not blockers else "BLOCKED",
        "ready": not blockers,
        "checks": checks,
        "blockers": blockers,
        "staging": staging,
        "targets": targets,
        "render_authorized": bool(job and job.render_authorized_at),
        "comfyui_prompt_submitted": False,
    }


def build_production_context(
    session: Session,
    episode_id: uuid.UUID,
    *,
    runtime: dict[str, Any] | None = None,
    application_settings: Any | None = None,
) -> dict[str, Any]:
    """Resolve all production state used by both Console and Preparation.

    This resolver is deliberately usable before Clip 1 exists.  It never
    creates Clips, Candidates, or RenderJobs.
    """
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise ValueError("episode does not exist")
    project = episode.project
    # LF2-R4T-F14-Q3: resolve_story_progress/resolve_next_production_target
    # no longer default runtime_first_enabled to True on their own -- this
    # is the ONE place this function resolves it, from the real
    # `application_settings` (AppSettings) already threaded in by every
    # production caller. When a caller genuinely has no settings object
    # (e.g. a minimal test harness), fall back to legacy (False) rather
    # than ever silently claiming runtime-first without a real source.
    runtime_first_enabled = (
        resolve_runtime_first_enabled(application_settings)
        if application_settings is not None
        else False
    )
    settings = resolve_effective_settings(
        project,
        episode,
        tuple(ensure_builtin_workflow_profiles(session, project)),
    )
    values = {item.key: item for item in settings.values}
    checks: list[dict[str, Any]] = []

    def check(
        status: str,
        code: str,
        domain: str,
        message: str,
        action_target: str | None = None,
    ) -> None:
        checks.append(
            {
                "status": status,
                "code": code,
                "domain": domain,
                "label": domain,
                "detail": message,
                "message": message,
                "action": action_target,
                "action_target": action_target,
            }
        )

    try:
        progress = resolve_story_progress(episode, runtime_first_enabled=runtime_first_enabled)
    except Exception as exc:
        progress = None
        check("BLOCKED", "STORY_POSITION_INVALID", "Story", str(exc), "/story")
    story_ready = bool(
        episode.bible_json
        and progress is not None
        and progress.act_id
        and progress.scene_id
        and progress.beat_id
    )
    if story_ready:
        check(
            "READY", "STORY_READY", "Story", "Episode Bible and current Act/Scene/Beat are ready."
        )
    else:
        check(
            "BLOCKED",
            "STORY_BEAT_MISSING",
            "Story",
            "Confirm an Episode Bible and at least one Act, Scene, and Beat.",
            "/story",
        )

    def _is_datetime_after(dt: datetime | None, target: datetime) -> bool:
        if dt is None:
            return False
        if dt.tzinfo is None and target.tzinfo is not None:
            dt = dt.replace(tzinfo=target.tzinfo)
        elif dt.tzinfo is not None and target.tzinfo is None:
            target = target.replace(tzinfo=dt.tzinfo)
        return dt >= target

    selection = None
    target = None
    try:
        target = resolve_next_production_target(
            session,
            episode_id,
            project_id=project.id,
            runtime_first_enabled=runtime_first_enabled,
        )
        selection = target.selection
        check(
            "READY",
            "WORKFLOW_READY",
            "Workflow",
            f"{selection.workflow_set.display_name} / {selection.profile.key}",
            "/workflows",
        )
    except (EpisodeResumeError, WorkflowSelectionError, ValueError) as exc:
        check("BLOCKED", "WORKFLOW_RESOLUTION_BLOCKED", "Workflow", str(exc), "/projects")

    preset = None
    preset_readiness = None
    preset_source = "UNSET"
    preset_snapshot: dict[str, Any] = {}
    try:
        preset, preset_source = resolve_reference_preset_source(
            session, project.id, episode=episode
        )
        preset_readiness = validate_reference_preset(session, preset)
        if preset_readiness.status != "BLOCKING":
            preset_snapshot = reference_preset_snapshot(session, preset)
        if preset_readiness.status == "BLOCKING":
            check(
                "BLOCKED",
                "REFERENCE_PRESET_INVALID",
                "References",
                "; ".join(preset_readiness.issues),
                "/references",
            )
        else:
            check(
                "READY",
                "REFERENCE_PRESET_READY",
                "References",
                f"{preset.display_name} is production eligible.",
                "/references",
            )
    except ReferenceAuthorityError as exc:
        check("BLOCKED", "REFERENCE_PRESET_MISSING", "References", str(exc), "/references")

    role = selection.role.value if selection else None
    profile = selection.profile if selection else None
    now = utcnow()
    cutoff = now - timedelta(seconds=300)

    all_commands = list(
        session.scalars(
            select(ProductionCommand)
            .where(ProductionCommand.episode_id == episode_id)
            .order_by(ProductionCommand.created_at.desc())
        )
    )

    active_production_command = None
    failed_production_command = None

    accepted_clip_indices = [
        c.clip_index for c in episode.clips if c.status == ClipStatus.ACCEPTED
    ]
    max_accepted_index = max(accepted_clip_indices) if accepted_clip_indices else 0

    for cmd in all_commands:
        if cmd.command_type in ("APPROVE", "REJECT"):
            continue

        is_fresh = (
            (cmd.heartbeat_at is not None and _is_datetime_after(cmd.heartbeat_at, cutoff))
            or (cmd.claimed_at is not None and _is_datetime_after(cmd.claimed_at, cutoff))
            or (cmd.heartbeat_at is None and cmd.claimed_at is None and cmd.created_at is not None and _is_datetime_after(cmd.created_at, cutoff))
        )
        holds_lease = bool(episode.active_production_command_id and episode.active_production_command_id == cmd.id)
        is_running_status = cmd.status in ("RUNNING", "STARTED") or (cmd.status == "PENDING" and is_fresh)

        if active_production_command is None and is_running_status and (holds_lease or is_fresh):
            cmd_target_idx = resolve_command_target_clip_index(cmd, session)
            if (
                cmd_target_idx is not None
                and cmd_target_idx > max_accepted_index
                and (target is None or cmd_target_idx == target.clip_index)
            ):
                active_production_command = cmd
        elif failed_production_command is None:
            is_failed_status = cmd.status in ("FAILED", "FAILED_RETRYABLE", "PHASE_B_FAILED", "RECOVERABLE")
            is_stale_in_flight = cmd.status in ("RUNNING", "STARTED", "PENDING", "PHASE_A_COMMITTED") and not is_fresh
            if (is_failed_status or is_stale_in_flight) and is_command_recovery_authoritative(
                cmd,
                episode,
                target,
                session,
                all_commands=all_commands,
            ):
                failed_production_command = cmd

    failed_pipeline_run = None
    if failed_production_command is not None and failed_production_command.pipeline_run_id:
        failed_pipeline_run = session.get(PipelineRun, failed_production_command.pipeline_run_id)
    selected_command = active_production_command or failed_production_command
    previous_beat_id = None
    if selected_command is not None:
        source_id = (selected_command.target_snapshot_json or {}).get("source_candidate_id")
        if source_id:
            try:
                source_candidate = session.get(Candidate, uuid.UUID(str(source_id)))
            except (ValueError, TypeError):
                source_candidate = None
            if source_candidate is not None:
                previous_beat_id = str(source_candidate.clip.beat_id) if source_candidate.clip.beat_id else None
    active_candidate = None
    if target is not None and target.clip_id is not None:
        clip = session.get(Clip, target.clip_id)
        if clip is not None:
            active_candidate = session.scalar(
                select(Candidate)
                .where(
                    Candidate.clip_id == clip.id,
                    Candidate.status.not_in(
                        (
                            CandidateStatus.REJECTED,
                            CandidateStatus.ABORTED,
                            CandidateStatus.FAILED,
                        )
                    ),
                    Candidate.superseded_at.is_(None),
                )
                .order_by(Candidate.candidate_number.desc())
                .limit(1)
            )
    if active_candidate is None:
        phase = "PRE_PLANNING"
    elif active_candidate.status in {
        CandidateStatus.PLANNED,
        CandidateStatus.PREPARED,
        CandidateStatus.QUEUED,
    }:
        phase = (
            "READY_TO_RENDER"
            if active_candidate.status is CandidateStatus.PREPARED
            else "PREPARING"
        )
    elif active_candidate.status is CandidateStatus.GENERATING:
        phase = "RENDERING"
    elif active_candidate.status is CandidateStatus.REVIEW_PENDING:
        phase = "REVIEW_PENDING"
    elif active_candidate.status is CandidateStatus.APPROVED:
        phase = "APPROVED"
    else:
        phase = "FAILED"

    active_render_job = None
    if active_candidate and active_candidate.render_jobs:
        for rj in active_candidate.render_jobs:
            if rj.status in (RenderJobStatus.QUEUED, RenderJobStatus.SUBMITTED, RenderJobStatus.RUNNING) or str(rj.status) in ("QUEUED", "SUBMITTED", "RUNNING"):
                active_render_job = rj
                break

    active_pipeline_run = session.scalar(
        select(PipelineRun)
        .where(
            PipelineRun.episode_id == episode_id,
            PipelineRun.status == "RUNNING",
        )
        .order_by(PipelineRun.created_at.desc())
        .limit(1)
    )
    current_target_index = target.clip_index if target else (max_accepted_index + 1)
    if active_pipeline_run is not None and not is_pipeline_run_authoritatively_active(
        active_pipeline_run, session, target_clip_index=current_target_index
    ):
        active_pipeline_run = None

    is_command_actively_running = active_production_command is not None
    is_command_stale = bool(
        selected_command is not None
        and not is_command_actively_running
        and (
            selected_command.status in ("PENDING", "STARTED", "PHASE_A_COMMITTED")
            or selected_command.error_code == "PRODUCTION_COMMAND_STALE"
        )
    )

    has_active_work = bool(
        active_render_job is not None
        or active_pipeline_run is not None
        or is_command_actively_running
        or (active_candidate is not None and active_candidate.status == CandidateStatus.GENERATING)
    )

    active_work_kind: str | None = None
    active_work_stage: str | None = None
    active_work_message: str | None = None

    if has_active_work:
        if active_render_job is not None:
            active_work_kind = "RENDER"
            active_work_stage = str(active_render_job.status.value if hasattr(active_render_job.status, "value") else active_render_job.status)
            active_work_message = f"Rendering candidate in ComfyUI ({active_work_stage})"
        elif is_command_actively_running and active_production_command is not None:
            active_work_kind = "COMMAND"
            active_work_stage = active_production_command.current_stage or active_production_command.status
            active_work_message = f"Production command in progress ({active_work_stage})"
        elif active_pipeline_run is not None:
            active_work_kind = "PIPELINE"
            active_work_stage = active_pipeline_run.stage
            active_work_message = f"Pipeline execution in progress ({active_pipeline_run.stage})"
        elif active_candidate is not None and active_candidate.status == CandidateStatus.GENERATING:
            active_work_kind = "RENDER"
            active_work_stage = "GENERATING"
            active_work_message = "Generating candidate media"

    video_context: Any = "N/A — START"
    audio_context: Any = "N/A — START"
    if role != "START" and profile is not None:
        config = dict(profile.runtime_config_json or {})
        video_context = config.get("video_context")
        audio_context = config.get("audio_context")
        if video_context is None:
            video_context = 22
        if audio_context is None:
            audio_context = 5 if role == "SPEAKER_FIX" else 22

    if target is not None and target.role.value == "START":
        check(
            "NOT_APPLICABLE",
            "NO_PREVIOUS_CANONICAL_REQUIRED",
            "Continuity",
            "START does not load a previous canonical latent.",
        )
    elif target is not None:
        check(
            "READY",
            "PREVIOUS_CANONICAL_READY",
            "Continuity",
            "Previous approved canonical is the only LOAD source.",
        )
    else:
        check(
            "BLOCKED",
            "CONTINUITY_UNRESOLVED",
            "Continuity",
            "Production target could not be resolved.",
            "/review",
        )

    runtime = runtime or {}
    for service, key, target_path in (
        ("ComfyUI", "comfyui_available", "/settings"),
        ("Local LLM", "llm_available", "/settings"),
    ):
        available = runtime.get(key)
        if available is True:
            check("READY", f"{key.upper()}_READY", service, f"{service} is reachable.")
        elif available is False:
            ownership = runtime.get(
                "llm_ownership" if key == "llm_available" else "comfyui_ownership"
            )
            if phase in {"READY_TO_RENDER", "PREPARING", "RENDERING", "REVIEW_PENDING", "APPROVED"} and key == "llm_available":
                check(
                    "WARNING",
                    f"{key.upper()}_NOT_REQUIRED",
                    service,
                    f"{service} is not required after Candidate preparation.",
                    target_path,
                )
            elif ownership == "APP_MANAGED":
                check(
                    "RESOURCE_TRANSITION_REQUIRED",
                    f"{key.upper()}_OFFLINE_STARTABLE",
                    service,
                    f"{service} is app-managed and can be started automatically.",
                    target_path,
                )
            else:
                check(
                    "BLOCKED",
                    f"{key.upper()}_OFFLINE",
                    service,
                    f"{service} is not currently reachable.",
                    target_path,
                )
        else:
            check(
                "WARNING",
                f"{key.upper()}_UNKNOWN",
                service,
                f"{service} status is not available; it will be checked before execution.",
                target_path,
            )

    switching = bool(runtime.get("switching"))
    check(
        "BLOCKED" if switching else "READY",
        "RESOURCE_TRANSITION_ACTIVE" if switching else "RESOURCES_READY",
        "Resources",
        (
            "Resource Manager is switching ownership."
            if switching
            else "No conflicting resource transition is active."
        ),
        "/settings" if switching else None,
    )
    active_jobs = (
        session.scalar(
            select(func.count(RenderJob.id)).where(
                RenderJob.status.in_(
                    (
                        RenderJobStatus.SUBMITTED,
                        RenderJobStatus.RUNNING,
                        RenderJobStatus.CANCEL_REQUESTED,
                    )
                )
            )
        )
        or 0
    )
    check(
        "BLOCKED" if active_jobs else "READY",
        "RENDER_JOB_CONFLICT" if active_jobs else "RENDER_QUEUE_READY",
        "Render queue",
        (
            f"{active_jobs} active RenderJob(s) must finish first."
            if active_jobs
            else "No conflicting RenderJob is active."
        ),
        "/production" if active_jobs else None,
    )
    if application_settings is not None:
        storage_paths = (
            application_settings.resolved_candidate_video_root,
            application_settings.resolved_candidate_latent_root,
        )
        storage_ready = all(
            (path.exists() and os.access(path, os.W_OK))
            or (path.parent.exists() and os.access(path.parent, os.W_OK))
            for path in storage_paths
        )
        check(
            "READY" if storage_ready else "BLOCKED",
            "STORAGE_READY" if storage_ready else "STORAGE_NOT_WRITABLE",
            "Storage",
            (
                "Candidate video and latent targets are writable."
                if storage_ready
                else "Candidate output storage is not writable."
            ),
            "/settings" if not storage_ready else None,
        )
    else:
        check(
            "WARNING",
            "STORAGE_UNVERIFIED",
            "Storage",
            "Storage will be verified before Candidate preparation.",
            "/settings",
        )
    pipeline_ready = (
        story_ready
        and selection is not None
        and preset_readiness is not None
        and preset_readiness.status != "BLOCKING"
    )
    check(
        "READY" if pipeline_ready else "BLOCKED",
        "PROMPT_PIPELINE_READY" if pipeline_ready else "PROMPT_PIPELINE_BLOCKED",
        "Prompt pipeline",
        (
            "StoryPacket, PromptMaster and deterministic injector inputs are resolvable."
            if pipeline_ready
            else "Story, Workflow and References must be ready before prompt planning."
        ),
        "/story" if not pipeline_ready else None,
    )
    check(
        "READY" if profile is not None else "BLOCKED",
        "INJECTOR_READY" if profile is not None else "INJECTOR_UNRESOLVED",
        "Injector",
        (
            "A validated semantic Workflow Profile is available."
            if profile is not None
            else "No validated Workflow Profile is available for injection."
        ),
        "/workflows" if profile is None else None,
    )

    candidate_render_preflight = None
    if active_candidate is not None:
        candidate_render_preflight = build_candidate_render_preflight(
            active_candidate,
            application_settings=application_settings,
            runtime=runtime,
            active_render_jobs=int(active_jobs),
        )
        render_blocker_codes = {
            "REFERENCE_STAGING_REQUIRED",
            "VIDEO_TARGET_INVALID",
            "LATENT_TARGET_INVALID",
            "COMFYUI_OFFLINE",
            "RENDER_JOB_CONFLICT",
        }
        for item in candidate_render_preflight["checks"]:
            if item["code"] in render_blocker_codes:
                check(
                    item["status"],
                    item["code"],
                    item["label"],
                    item["detail"],
                    item["action_target"],
                )

    supported_controls = {"seed": "SUPPORTED", "ref_image_size": "SUPPORTED"}
    protected_controls = {"video_context", "audio_context"}
    generation = {
        key: {
            "value": item.value,
            "source": item.source,
            "state": item.state,
            "editable": key in supported_controls,
            "support": supported_controls.get(
                key,
                "PROTECTED" if key in protected_controls else "FIXED",
            ),
        }
        for key, item in values.items()
        if key
        in {
            "resolution",
            "fps",
            "clip_duration_sec",
            "audio_sample_rate",
            "ref_image_size",
            "seed_policy",
        }
    }
    generation["seed"] = {
        "value": None,
        "source": "CANDIDATE",
        "state": "MISSING",
        "editable": True,
        "support": "SUPPORTED",
    }
    if target is not None and target.role.value == "START":
        load_policy = "NOT_APPLICABLE"
    else:
        load_policy = "PREVIOUS_APPROVED_CANONICAL"
    planning_blocked = any(
        item["status"] == "BLOCKED"
        for item in checks
        if item["domain"] != "ComfyUI" or phase != "PRE_PLANNING"
    )
    render_blocked = any(
        item["status"] in {"BLOCKED", "ERROR"}
        for item in checks
        if item["domain"] not in {"Local LLM", "ComfyUI"} or phase == "READY_TO_RENDER"
    )
    if candidate_render_preflight is not None:
        render_blocked = not candidate_render_preflight["ready"]

    # Calculate allowed actions eligibility deterministically from backend state
    active_status = active_candidate.status if active_candidate else None

    can_plan_eligible = active_candidate is None and not planning_blocked
    can_plan_code = (
        "ELIGIBLE"
        if can_plan_eligible
        else ("PLANNING_BLOCKED" if planning_blocked else "ACTIVE_CANDIDATE_EXISTS")
    )
    can_plan_reason = (
        "OK"
        if can_plan_eligible
        else (
            "Planning inputs are blocked by preflight errors."
            if planning_blocked
            else "An active candidate already exists for this clip."
        )
    )

    render_preflight_ready = bool(
        candidate_render_preflight and candidate_render_preflight["ready"]
    )
    can_render_eligible = active_status is CandidateStatus.PREPARED and render_preflight_ready
    can_render_code = (
        "ELIGIBLE"
        if can_render_eligible
        else (
            "CANDIDATE_NOT_PREPARED"
            if active_status != CandidateStatus.PREPARED
            else "RENDER_PREFLIGHT_BLOCKED"
        )
    )
    can_render_reason = (
        "OK"
        if can_render_eligible
        else (
            "Candidate must be in PREPARED state to render."
            if active_status != CandidateStatus.PREPARED
            else "Render preflight checks failed."
        )
    )

    can_review_eligible = active_status is CandidateStatus.REVIEW_PENDING
    can_review_code = "ELIGIBLE" if can_review_eligible else "NO_REVIEW_PENDING"
    can_review_reason = (
        "OK" if can_review_eligible else "No candidate is currently awaiting human review."
    )

    can_approve_eligible = active_status is CandidateStatus.REVIEW_PENDING
    can_approve_code = "ELIGIBLE" if can_approve_eligible else "NO_REVIEW_PENDING"
    can_approve_reason = (
        "OK" if can_approve_eligible else "No candidate is currently awaiting human review."
    )

    can_reject_eligible = active_status is CandidateStatus.REVIEW_PENDING
    can_reject_code = "ELIGIBLE" if can_reject_eligible else "NO_REVIEW_PENDING"
    can_reject_reason = (
        "OK" if can_reject_eligible else "No candidate is currently awaiting human review."
    )

    can_speaker_fix_eligible = role == "CONTINUE" and selection is not None
    can_speaker_fix_code = "ELIGIBLE" if can_speaker_fix_eligible else "START_CLIP_INELIGIBLE"
    can_speaker_fix_reason = (
        "OK"
        if can_speaker_fix_eligible
        else "Speaker Fix is only applicable for continuation clips."
    )

    actions = {
        "can_plan": {
            "eligible": can_plan_eligible,
            "code": can_plan_code,
            "reason": can_plan_reason,
        },
        "can_render": {
            "eligible": can_render_eligible,
            "code": can_render_code,
            "reason": can_render_reason,
        },
        "can_review": {
            "eligible": can_review_eligible,
            "code": can_review_code,
            "reason": can_review_reason,
        },
        "can_approve": {
            "eligible": can_approve_eligible,
            "code": can_approve_code,
            "reason": can_approve_reason,
        },
        "can_reject": {
            "eligible": can_reject_eligible,
            "code": can_reject_code,
            "reason": can_reject_reason,
        },
        "can_speaker_fix": {
            "eligible": can_speaker_fix_eligible,
            "code": can_speaker_fix_code,
            "reason": can_speaker_fix_reason,
        },
    }

    if has_active_work:
        primary_action = "PRODUCTION_RUNNING"
    elif (progress is not None and progress.status == "EPISODE_COMPLETE") or episode.production_status == ProductionStatus.COMPLETE:
        primary_action = "EPISODE_COMPLETE"
    elif active_status is CandidateStatus.REVIEW_PENDING:
        primary_action = "OPEN_REVIEW"
    elif active_status is CandidateStatus.PREPARED:
        primary_action = "INSPECT_PREPARED"
    elif failed_production_command is not None and (
        failed_production_command.retryable
        or failed_production_command.status in ("FAILED", "FAILED_RETRYABLE", "PHASE_B_FAILED", "RECOVERABLE")
    ):
        if failed_production_command.retry_strategy == "RESUME_CHECKPOINT":
            primary_action = "RESUME_PRODUCTION"
        elif failed_production_command.command_type == "ADVANCE_AFTER_APPROVAL":
            primary_action = "RETRY_NEXT_GENERATION"
        else:
            primary_action = "RETRY_REGENERATION"
    elif planning_blocked:
        primary_action = "BLOCKED"
    elif target is not None and target.clip_index == 1:
        primary_action = "START_PRODUCTION"
    else:
        primary_action = "GENERATE_NEXT_CLIP"

    return {
        "episode_id": str(episode.id),
        "project_id": str(project.id),
        "has_active_work": has_active_work,
        "active_work_detail": {
            "kind": active_work_kind,
            "stage": active_work_stage,
            "message": active_work_message,
        },
        "next_clip_number": target.clip_index if target else (max_accepted_index + 1),
        "clip_id": str(target.clip_id) if target and target.clip_id else None,
        "clip_mode": role,
        "workflow_role": role,
        "workflow_set": {
            "key": selection.workflow_set.key if selection else None,
            "display_name": selection.workflow_set.display_name if selection else None,
            "source": settings.workflow_set_source,
        },
        "resolved_profile": {
            "key": profile.key if profile else None,
            "display_name": profile.display_name if profile else None,
        },
        "phase": phase,
        "active_candidate": {
            "id": str(active_candidate.id) if active_candidate else None,
            "candidate_number": active_candidate.candidate_number if active_candidate else None,
            "status": active_candidate.status.value if active_candidate else None,
            "render_job_id": (
                str(max(active_candidate.render_jobs, key=lambda item: item.attempt_number).id)
                if active_candidate and active_candidate.render_jobs
                else None
            ),
        },
        "production_command": {
            "id": (
                str(active_production_command.id)
                if active_production_command is not None
                else str(failed_production_command.id)
                if failed_production_command is not None
                else None
            ),
            "status": (
                active_production_command.status
                if active_production_command is not None
                else failed_production_command.status
                if failed_production_command is not None
                else None
            ),
            "is_active": is_command_actively_running,
            "is_stale": is_command_stale,
            "command_type": active_production_command.command_type
            if active_production_command is not None
            else failed_production_command.command_type
            if failed_production_command is not None
            else None,
            "current_stage": active_production_command.current_stage
            if active_production_command is not None
            else failed_production_command.current_stage
            if failed_production_command is not None
            else None,
            "error_code": selected_command.error_code
            if selected_command is not None
            else None,
            "error_message": selected_command.error_message
            if selected_command is not None
            else None,
            "pipeline_run_id": str(failed_pipeline_run.id)
            if failed_pipeline_run is not None
            else str(active_production_command.pipeline_run_id)
            if active_production_command is not None and active_production_command.pipeline_run_id
            else None,
            "retryable": bool(selected_command is not None and selected_command.retryable),
            "attempt_count": selected_command.attempt_count if selected_command is not None else 0,
            "last_successful_stage": (
                selected_command.last_successful_stage if selected_command is not None else None
            ),
            "retry_strategy": selected_command.retry_strategy if selected_command is not None else None,
            "stage_started_at": (
                selected_command.stage_started_at.isoformat()
                if selected_command is not None and selected_command.stage_started_at
                else None
            ),
            "heartbeat_at": (
                selected_command.heartbeat_at.isoformat()
                if selected_command is not None and selected_command.heartbeat_at
                else None
            ),
            "last_transition_at": (
                selected_command.last_transition_at.isoformat()
                if selected_command is not None and selected_command.last_transition_at
                else None
            ),
            "checkpoint": dict(selected_command.checkpoint_json or {}) if selected_command is not None else {},
            "failure_evidence": (
                dict(selected_command.failure_evidence_json or {})
                if selected_command is not None
                else {}
            ),
        },
        "story_position_provenance": {
            "previous_beat_id": previous_beat_id,
            "current_beat_id": (
                (target.story_position or {}).get("beat_id") if target is not None else None
            ),
            "current_beat_clip_number": (
                (target.story_position or {}).get("beat_clip_number") if target is not None else None
            ),
            "current_beat_accepted_clip_count": (
                (target.story_position or {}).get("accepted_clip_count") if target is not None else None
            ),
            "current_clip_index": target.clip_index if target is not None else None,
        },
        "reference_preset": {
            "id": str(preset.id) if preset else None,
            "display_name": preset.display_name if preset else None,
            "version": preset.version if preset else None,
            "status": preset_readiness.status if preset_readiness else "BLOCKED",
            "source": preset_source,
            "members": preset_snapshot.get("members", []),
        },
        "previous_canonical": {
            "clip_id": str(target.last_canonical_clip_id)
            if target and target.last_canonical_clip_id
            else None,
            "candidate_id": str(target.last_canonical_candidate_id)
            if target and target.last_canonical_candidate_id
            else None,
            "load_latent_path": target.load_latent_path if target else None,
        },
        "load_policy": load_policy,
        "save_policy": "CURRENT_CANDIDATE",
        "video_context": video_context,
        "audio_context": audio_context,
        "story_position": {
            "status": progress.status if progress else "STORY_PLAN_REQUIRED",
            "act_id": progress.act_id if progress else None,
            "scene_id": progress.scene_id if progress else None,
            "beat_id": progress.beat_id if progress else None,
            "accepted_clip_count": progress.accepted_clip_count if progress else 0,
        },
        "generation": generation,
        "runtime": {
            "llm_available": runtime.get("llm_available"),
            "comfyui_available": runtime.get("comfyui_available"),
            "llm_ownership": runtime.get("llm_ownership"),
            "comfyui_ownership": runtime.get("comfyui_ownership"),
            "state": runtime.get("state"),
            "owner": runtime.get("owner"),
        },
        "preflight": {
            "ready": True
            if phase in {"REVIEW_PENDING", "APPROVED", "COMPLETE"}
            else (
                not planning_blocked
                if phase in {"PRE_PLANNING", "PREPARING"}
                else not render_blocked
            ),
            "checks": checks,
            "planning_ready": not planning_blocked,
            "render_ready": not render_blocked,
        },
        "planning_readiness": {
            "state": "READY" if not planning_blocked else "BLOCKED",
            "ready": not planning_blocked,
        },
        "render_readiness": {
            "state": "READY" if not render_blocked else "BLOCKED",
            "ready": not render_blocked,
        },
        "first_render_readiness": {
            "ready": phase == "READY_TO_RENDER" and not render_blocked,
            "checks": checks,
        },
        "render_preflight": candidate_render_preflight,
        "actions": actions,
        "primary_action": primary_action,
        "authority": {
            "target_snapshot": target.snapshot() if target else None,
            "story_authority": dict(target.story_position) if target else {},
            "beat_execution_plan": dict(target.beat_execution_plan) if target else {},
            "runtime_snapshot": dict(target.runtime_snapshot) if target else {},
            "backend_authoritative": True,
            "legacy_unresolved_allowed_for_new_clip": False,
        },
    }
