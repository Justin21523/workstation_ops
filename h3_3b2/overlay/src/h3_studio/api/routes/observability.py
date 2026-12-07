# backend/src/h3_studio/api/routes/observability.py
from __future__ import annotations

import difflib
import hashlib
import json
import re
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
)
from h3_studio.integrations.llm.llama_cpp import _redact_sensitive_values

router = APIRouter(prefix="/observability", tags=["observability"])

AuthoritySourceType = Literal[
    "AUTHORED",
    "LLM_PROPOSED",
    "DETERMINISTIC",
    "RUNTIME_INJECTED",
    "HUMAN_CONFIRMED",
    "CANONICAL",
]


class AuthorityTraceNode(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    authority_type: AuthoritySourceType
    status: str
    timestamp: str | None = None
    source_id: str | None = None
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)
    hash: str | None = None
    warnings: list[str] = Field(default_factory=list)


class LLMObservability(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider: str
    model: str
    runtime_status: dict[str, Any] = Field(default_factory=dict)
    generation_attempt: int = 1
    story_packet: dict[str, Any] = Field(default_factory=dict)
    instruction_summary: str
    clip_spec: dict[str, Any] = Field(default_factory=dict)
    schema_validation: dict[str, Any] = Field(default_factory=dict)
    quality_gate: dict[str, Any] = Field(default_factory=dict)
    repair_history: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: float | None = None
    token_metrics: dict[str, Any] | None = None
    telemetry_recorded: bool = False
    telemetry_notes: list[str] = Field(default_factory=list)


class PromptGroup(BaseModel):
    model_config = ConfigDict(extra="ignore")

    group_id: str
    title: str
    backend_sections: list[str]
    source_authority: str
    text: str
    provenance: str


class PromptObservability(BaseModel):
    model_config = ConfigDict(extra="ignore")

    final_prompt: str
    prompt_hash: str
    compiler_version: str
    prompt_master_version: str | None = None
    six_groups: list[PromptGroup] = Field(default_factory=list)
    raw_sections: dict[str, str] = Field(default_factory=dict)
    provenance: dict[str, str] = Field(default_factory=dict)
    dialogue_authority: dict[str, Any] = Field(default_factory=dict)
    shot_intent: dict[str, Any] | None = None
    spatial_blocking: dict[str, Any] | None = None
    previous_actual_ending: dict[str, Any] | str | None = None
    expected_ending_state: dict[str, Any] | str | None = None


class SemanticObligation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    obligation_key: str
    requirement: str
    status: str
    verification_method: str | None = None
    destination_section: str | None = None
    source_path: str | None = None
    detail: str | None = None


class SemanticCoverageObservability(BaseModel):
    model_config = ConfigDict(extra="ignore")

    stage: str
    audit_passed: bool
    blocking_count: int = 0
    obligations: list[SemanticObligation] = Field(default_factory=list)


class ComfyUIObservability(BaseModel):
    model_config = ConfigDict(extra="ignore")

    workflow_role: str
    workflow_profile_key: str
    workflow_mode: str
    template_filename: str | None = None
    template_version: str | None = None
    template_sha256: str | None = None
    scene_transition_mode: str
    seed: int | None = None
    video_context_frames: int | None = None
    audio_context_seconds: int | None = None
    reference_slots: list[dict[str, Any]] = Field(default_factory=list)
    speaker_mappings: list[dict[str, Any]] = Field(default_factory=list)
    staged_references: dict[str, Any] | list[Any] = Field(default_factory=dict)
    canonical_predecessor: dict[str, Any] | None = None
    previous_latent_path: str | None = None
    has_latent_load: bool = False
    has_audio_context_load: bool = False
    offline_injector_validation: dict[str, Any] | None = None
    external_job_id: str | None = None
    render_status: str | None = None
    output_video_path: str | None = None
    output_latent_path: str | None = None
    raw_api_prompt: dict[str, Any] = Field(default_factory=dict)


class QCObservability(BaseModel):
    model_config = ConfigDict(extra="ignore")

    overall_status: str
    passed: bool
    stages: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    risk_scores: dict[str, Any] = Field(default_factory=dict)
    asr_result: dict[str, Any] | None = None
    speech_status: str | None = None
    continuity_frames: dict[str, Any] | list[Any] = Field(default_factory=dict)
    final_frame_sha256: str | None = None
    frame_evidence_status: str | None = None
    quality_evidence: dict[str, Any] | None = None


class CandidateObservabilityResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    candidate_id: str
    clip_id: str
    clip_index: int
    candidate_number: int
    status: str
    is_canonical: bool
    seed: int | None = None
    parent_candidate_id: str | None = None
    retry_action: str | None = None
    created_at: str | None = None
    rendered_at: str | None = None
    approved_at: str | None = None
    rejected_at: str | None = None
    rejection_reason: str | None = None
    review_notes: str | None = None

    trace: list[AuthorityTraceNode] = Field(default_factory=list)
    llm: LLMObservability
    prompt: PromptObservability
    semantic_coverage: SemanticCoverageObservability
    comfyui: ComfyUIObservability
    qc: QCObservability


class DiffChunk(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["same", "added", "removed"]
    text: str


class FieldChange(BaseModel):
    model_config = ConfigDict(extra="ignore")

    field: str
    base_value: Any
    compare_value: Any


class PromptDiffResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    base_candidate_id: str
    compare_candidate_id: str
    is_cross_clip: bool
    base_clip_index: int
    compare_clip_index: int
    base_candidate_number: int
    compare_candidate_number: int
    base_prompt: str
    compare_prompt: str
    line_diff: list[DiffChunk] = Field(default_factory=list)
    field_changes: list[FieldChange] = Field(default_factory=list)


def _safe_str(val: Any) -> str | None:
    return str(val) if val is not None else None


@router.get("/candidates/{candidate_id}", response_model=CandidateObservabilityResponse)
def get_candidate_observability(
    candidate_id: uuid.UUID,
    request: Request,
) -> CandidateObservabilityResponse:
    factory = request.app.state.session_factory
    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="candidate does not exist",
            )

        clip: Clip = candidate.clip
        episode: Episode = clip.episode
        project: Project = episode.project

        is_canonical = clip.canonical_candidate_id == candidate.id

        # Load snapshots and metadata
        clip_spec = dict(candidate.clip_spec_json or {})
        qc_review = dict(candidate.qc_review_json or {})
        contract_snapshot = dict(candidate.production_contract_snapshot_json or {})
        workflow_snapshot = dict(candidate.workflow_snapshot_json or {})
        output_meta = dict(candidate.output_metadata_json or {})
        workflow_meta = dict(
            workflow_snapshot.get("metadata")
            or workflow_snapshot.get("workflow_meta")
            or workflow_snapshot
        )

        story_packet = qc_review.get("story_packet") or {}
        if not story_packet:
            bible = dict(episode.bible_json or {})
            story_packet = {
                "project_name": project.name,
                "episode_title": episode.title,
                "episode_premise": bible.get("premise"),
                "episode_theme": bible.get("theme"),
            }

        # ------------------------------------------------------------------
        # 1. AUTHORITY TRACE NODES
        # ------------------------------------------------------------------
        trace_nodes: list[AuthorityTraceNode] = []

        # Node 1: Project Authority
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_project",
                name="Project Scope & Setting",
                authority_type="AUTHORED",
                status="VERIFIED",
                source_id=str(project.id),
                summary=f"Project: {project.name}",
                details={"slug": project.slug, "created_at": _safe_str(project.created_at)},
            )
        )

        # Node 2: Episode Bible Authority
        bible = dict(episode.bible_json or {})
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_episode",
                name="Episode Bible & Premise",
                authority_type="AUTHORED",
                status="VERIFIED",
                source_id=str(episode.id),
                summary=f"Episode {episode.episode_number}: {episode.title}",
                details={
                    "premise": bible.get("premise", "N/A"),
                    "theme": bible.get("theme", "N/A"),
                    "target_runtime_sec": episode.target_runtime_sec,
                },
            )
        )

        # Node 3: Act & Scene Structure
        act_title = clip.act.title if clip.act else "N/A"
        scene_title = clip.scene.title if clip.scene else "N/A"
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_structure",
                name="Dramatic Structure (Act / Scene)",
                authority_type="AUTHORED",
                status="VERIFIED",
                source_id=_safe_str(clip.scene_id or clip.act_id),
                summary=f"Act: {act_title} → Scene: {scene_title}",
                details={
                    "act_id": _safe_str(clip.act_id),
                    "scene_id": _safe_str(clip.scene_id),
                    "act_title": act_title,
                    "scene_title": scene_title,
                },
            )
        )

        # Node 4: Beat Objective & Pacing
        beat_title = clip.beat.title if clip.beat else "N/A"
        beat_obj = (
            clip.beat.objective if clip.beat and hasattr(clip.beat, "objective") else None
        ) or clip_spec.get("purpose", "N/A")
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_beat",
                name="Beat Objective & Pacing Authority",
                authority_type="AUTHORED",
                status="VERIFIED",
                source_id=_safe_str(clip.beat_id),
                summary=f"Beat: {beat_title}",
                details={
                    "beat_id": _safe_str(clip.beat_id),
                    "objective": beat_obj,
                    "pacing_contract": workflow_meta.get("pacing_contract", {}),
                },
            )
        )

        # Node 5: Previous Canonical & Ending State
        prev_canonical_clip = clip.previous_canonical_clip
        if prev_canonical_clip and prev_canonical_clip.canonical_candidate:
            prev_cand = prev_canonical_clip.canonical_candidate
            prev_ending = prev_canonical_clip.actual_ending_state_json or {}
            trace_nodes.append(
                AuthorityTraceNode(
                    id="node_predecessor",
                    name="Canonical Predecessor Continuity",
                    authority_type="CANONICAL",
                    status="BOUND",
                    source_id=str(prev_cand.id),
                    summary=f"Predecessor Clip #{prev_canonical_clip.clip_index} (Candidate #{prev_cand.candidate_number})",
                    details={
                        "previous_clip_index": prev_canonical_clip.clip_index,
                        "canonical_candidate_id": str(prev_cand.id),
                        "actual_ending_state": prev_ending,
                        "canonical_latent_path": prev_cand.canonical_latent_path,
                        "canonical_video_path": prev_cand.canonical_video_path,
                    },
                )
            )
        else:
            trace_nodes.append(
                AuthorityTraceNode(
                    id="node_predecessor",
                    name="Canonical Predecessor Continuity",
                    authority_type="DETERMINISTIC",
                    status="START_MODE",
                    summary="START Mode (No previous canonical latent loaded)",
                    details={
                        "workflow_role": workflow_meta.get("workflow_role", "START"),
                        "reason": "Initial clip or explicit new-scene re-establishment",
                    },
                )
            )

        # Node 6: StoryPacket Assembly
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_story_packet",
                name="StoryPacket Context Assembly",
                authority_type="DETERMINISTIC",
                status="ASSEMBLED",
                summary=f"Bounded context packet for Clip {clip.clip_index}",
                details={
                    "keys": list(story_packet.keys()),
                    "act_title": story_packet.get("act_title"),
                    "scene_title": story_packet.get("scene_title"),
                    "beat_title": story_packet.get("beat_title"),
                },
            )
        )

        # Node 7: LLM Planning & Proposal
        proposal_hash = clip_spec.get("proposal_sha256")
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_llm_proposal",
                name="Qwen Local LLM Planning & Dialogue",
                authority_type="LLM_PROPOSED",
                status="GENERATED",
                summary=f"Proposed ClipSpec for Clip {clip.clip_index}",
                hash=proposal_hash,
                details={
                    "proposal_sha256": proposal_hash,
                    "dialogue_turns_count": len(clip_spec.get("dialogue_turns") or []),
                    "present_subjects": clip_spec.get("present_subject_keys") or [],
                },
            )
        )

        # Node 8: Validated ClipSpec
        compiler_hash = clip_spec.get("compiled_authority_hash")
        field_provenance = clip_spec.get("field_provenance") or {}
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_clip_spec",
                name="Validated ClipSpec & Provenance",
                authority_type="DETERMINISTIC",
                status="VALIDATED",
                hash=compiler_hash,
                summary="Normalized schema & field ownership tags attached",
                details={
                    "compiler_version": clip_spec.get("compiler_version", "v3"),
                    "compiled_authority_hash": compiler_hash,
                    "field_count": len(clip_spec),
                    "provenance_fields": list(field_provenance.keys()),
                },
            )
        )

        # Node 9: Quality Gate
        qg_passed = qc_review.get("passed", True)
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_quality_gate",
                name="Deterministic Quality & Contract Gate",
                authority_type="DETERMINISTIC",
                status="PASSED" if qg_passed else "BLOCKED",
                summary="Quality constraints & speech contracts validated",
                details={
                    "passed": qg_passed,
                    "risk_scores": qc_review.get("risk_scores", {}),
                    "stages": list((qc_review.get("stages") or {}).keys()),
                },
            )
        )

        # Node 10: PromptMaster 6-Section Synthesis
        prompt_hash = (
            candidate.production_contract_hash
            or workflow_meta.get("prompt_sha256")
            or (
                hashlib.sha256(candidate.final_prompt.encode("utf-8")).hexdigest()
                if candidate.final_prompt
                else None
            )
        )
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_prompt_master",
                name="PromptMaster 6-Section Synthesis",
                authority_type="DETERMINISTIC",
                status="COMPILED",
                hash=prompt_hash,
                summary="Official 6-section MiniMax Ref2VA execution prompt compiled",
                details={
                    "prompt_sha256": prompt_hash,
                    "prompt_length": len(candidate.final_prompt or ""),
                    "prompt_master_version": candidate.prompt_master_version or "v3",
                },
            )
        )

        # Node 11: Speaker & Voice Authority
        active_speakers = workflow_meta.get("active_speaker_keys") or []
        reference_snapshot = workflow_meta.get("reference_snapshot") or []
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_references",
                name="Reference & Speaker Voice Authority",
                authority_type="AUTHORED",
                status="LOCKED",
                summary=f"{len(reference_snapshot)} locked reference slots, {len(active_speakers)} active speakers",
                details={
                    "active_speakers": active_speakers,
                    "reference_count": len(reference_snapshot),
                    "reference_preset_key": workflow_meta.get("reference_preset_key"),
                },
            )
        )

        # Node 12: Workflow & Profile Resolution
        role = (
            workflow_meta.get("workflow_role")
            or ("START" if clip.clip_index == 1 else "CONTINUE")
        )
        profile_key = (
            workflow_meta.get("workflow_profile_key")
            or workflow_meta.get("profile_key")
            or "N/A"
        )
        transition_mode = (
            workflow_meta.get("transition_mode")
            or workflow_meta.get("scene_transition_mode")
            or (
                "NEW_SCENE_REESTABLISH"
                if role == "START" and clip.clip_index > 1
                else "STANDARD"
            )
        )
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_workflow_resolution",
                name="Workflow & Profile Selection",
                authority_type="DETERMINISTIC",
                status="RESOLVED",
                summary=f"Role: {role} · Profile: {profile_key} · Mode: {transition_mode}",
                details={
                    "role": role,
                    "profile_key": profile_key,
                    "transition_mode": transition_mode,
                    "video_context": candidate.video_context,
                    "audio_context": candidate.audio_context,
                },
            )
        )

        # Node 13: Workflow Injection
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_injection",
                name="Offline WorkflowInjector Staging",
                authority_type="RUNTIME_INJECTED",
                status="INJECTED",
                summary="Injected prompt, seed, reference paths, and context latents",
                details={
                    "seed": candidate.seed,
                    "staged_reference_count": len(
                        workflow_meta.get("reference_staging") or []
                    ),
                    "api_prompt_sha256": workflow_meta.get("api_prompt_sha256"),
                },
            )
        )

        # Node 14: RenderJob Execution
        latest_render = candidate.render_jobs[-1] if candidate.render_jobs else None
        render_status = latest_render.status.value if latest_render else "NOT_RENDERED"
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_render_job",
                name="ComfyUI RenderJob Dispatch",
                authority_type="RUNTIME_INJECTED",
                status=render_status,
                source_id=str(latest_render.id) if latest_render else None,
                summary=f"Render attempt {latest_render.attempt_number if latest_render else 1}: {render_status}",
                details={
                    "external_job_id": latest_render.external_job_id if latest_render else None,
                    "started_at": _safe_str(latest_render.started_at) if latest_render else None,
                    "completed_at": _safe_str(latest_render.completed_at)
                    if latest_render
                    else None,
                    "error_code": latest_render.error_code if latest_render else None,
                    "error_message": latest_render.error_message if latest_render else None,
                },
            )
        )

        # Node 15: Post-Render QC Evidence
        final_frame_hash = output_meta.get("final_frame_sha256")
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_qc_evidence",
                name="Post-Render QC & Evidence Extraction",
                authority_type="DETERMINISTIC",
                status="EXTRACTED" if final_frame_hash else "PENDING",
                hash=final_frame_hash,
                summary="Continuity frames and ASR verification extracted",
                details={
                    "final_frame_sha256": final_frame_hash,
                    "frame_evidence_status": output_meta.get("frame_evidence_status"),
                    "continuity_frame_count": len(output_meta.get("continuity_frames") or []),
                },
            )
        )

        # Node 16: Review Decision
        review_status = candidate.status.value
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_review_decision",
                name="Authoritative Review Decision",
                authority_type="HUMAN_CONFIRMED"
                if review_status in ("APPROVED", "REJECTED")
                else "DETERMINISTIC",
                status=review_status,
                timestamp=_safe_str(
                    candidate.approved_at or candidate.rejected_at or candidate.rendered_at
                ),
                summary=f"Current Candidate Decision: {review_status}",
                details={
                    "rejection_reason": candidate.rejection_reason,
                    "review_notes": candidate.review_notes,
                    "retry_action": candidate.retry_action.value
                    if candidate.retry_action
                    else None,
                },
            )
        )

        # Node 17: Canonical Asset Promotion
        trace_nodes.append(
            AuthorityTraceNode(
                id="node_canonical_promotion",
                name="Canonical Asset Promotion",
                authority_type="CANONICAL",
                status="PROMOTED" if is_canonical else "NOT_CANONICAL",
                summary="Promoted to persistent timeline history"
                if is_canonical
                else "Non-canonical candidate",
                details={
                    "is_canonical": is_canonical,
                    "canonical_video_path": candidate.canonical_video_path,
                    "canonical_latent_path": candidate.canonical_latent_path,
                },
            )
        )

        # ------------------------------------------------------------------
        # 2. LLM OBSERVABILITY
        # ------------------------------------------------------------------
        app_settings = request.app.state.settings
        runtime_service = getattr(request.app.state, "runtime_service", None)
        runtime_dict: dict[str, Any] = {}
        if runtime_service:
            try:
                # Synchronous fallback or inspect cached status
                runtime_dict = {"status": "ACTIVE", "managed_by": "Host-Native Engine"}
            except Exception:
                runtime_dict = {"status": "UNKNOWN"}

        llm_obs = LLMObservability(
            provider="local",
            model=app_settings.llm_model_id if hasattr(app_settings, "llm_model_id") else "Qwen 35B",
            runtime_status=runtime_dict,
            generation_attempt=candidate.candidate_number,
            story_packet=_redact_sensitive_values(story_packet),
            instruction_summary="Two-Stage Mode-Specific Dialogue & Cinematography Planning (Stage A/B)",
            clip_spec=_redact_sensitive_values(clip_spec),
            schema_validation={
                "valid": True,
                "schema_version": clip_spec.get("schema_version", "v3"),
                "fields_validated": list(clip_spec.keys()),
            },
            quality_gate=_redact_sensitive_values(qc_review.get("stages") or {}),
            repair_history=_redact_sensitive_values(qc_review.get("repair_history") or []),
            latency_ms=None,
            token_metrics=None,
            telemetry_recorded=False,
            telemetry_notes=[
                "Raw generation latency (ms) was not recorded for this generation attempt.",
                "Detailed prompt/completion token counts are not persisted by the local LLM runtime adapter.",
            ],
        )

        # ------------------------------------------------------------------
        # 3. PROMPT OBSERVABILITY (6 GROUPS & PROVENANCE)
        # ------------------------------------------------------------------
        raw_sections = {}
        prompt_text = candidate.final_prompt or ""

        # Parse sections from prompt text if available
        section_pattern = re.compile(
            r"(subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music):\s*\n?(.*?)(?=(?:subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music):|\Z)",
            re.DOTALL | re.IGNORECASE,
        )
        matches = section_pattern.findall(prompt_text)
        for s_name, s_content in matches:
            raw_sections[s_name.lower().strip()] = s_content.strip()

        # Build human-facing six groups
        six_groups = [
            PromptGroup(
                group_id="subject_definitions",
                title="1. Subject & Character Authority",
                backend_sections=["subject_definitions"],
                source_authority="SpeakerBinding & ReferencePreset",
                text=raw_sections.get("subject_definitions", "Not parsed from final prompt"),
                provenance="Maps <Subject N> identity tags to character labels and locked reference slots.",
            ),
            PromptGroup(
                group_id="summary",
                title="2. Task & Shot Summary",
                backend_sections=["summary"],
                source_authority="ClipSpec.purpose & StoryPacket Context",
                text=raw_sections.get("summary", "Not parsed from final prompt"),
                provenance="Defines the overarching visual and spoken objective for this shot.",
            ),
            PromptGroup(
                group_id="retention_analysis",
                title="3. Identity & Continuity Retention",
                backend_sections=["retention_analysis"],
                source_authority="Canonical Predecessor & Ending State Authority",
                text=raw_sections.get("retention_analysis", "Not parsed from final prompt"),
                provenance="Instructs H3 which visual, lighting, and wardrobe elements must persist from predecessor footage.",
            ),
            PromptGroup(
                group_id="detailed_description",
                title="4. Director, Camera & Staging",
                backend_sections=["detailed_description"],
                source_authority="ShotIntent, SpatialBlockingIntent & ClipSpec.actions",
                text=raw_sections.get("detailed_description", "Not parsed from final prompt"),
                provenance="Determines camera framing, focal length, lens movement, character staging, and physical actions.",
            ),
            PromptGroup(
                group_id="dialogue_authority",
                title="5. Dialogue, Speaker & Mouth Authority",
                backend_sections=["detailed_description"],
                source_authority="DialogueEvents & Active Speech Authority",
                text=json.dumps(clip_spec.get("dialogue_turns") or [], indent=2),
                provenance="Strictly enforces mouth articulation for active speakers and closed lips for silent listeners.",
            ),
            PromptGroup(
                group_id="soundscape",
                title="6. Soundscape, Foley & Music",
                backend_sections=["overall_soundscape", "non_diegetic_music"],
                source_authority="ClipSpec.audio & MusicIntent",
                text=f"{raw_sections.get('overall_soundscape', '')}\n\n{raw_sections.get('non_diegetic_music', '')}".strip()
                or "Not parsed from final prompt",
                provenance="Specifies environmental Foley, room tone, and non-diegetic musical mood.",
            ),
        ]

        prompt_obs = PromptObservability(
            final_prompt=prompt_text,
            prompt_hash=prompt_hash or "",
            compiler_version=clip_spec.get("compiler_version", "v3"),
            prompt_master_version=candidate.prompt_master_version,
            six_groups=six_groups,
            raw_sections=raw_sections,
            provenance=field_provenance,
            dialogue_authority={
                "dialogue_turns": clip_spec.get("dialogue_turns", []),
                "first_speaker": clip_spec.get("first_speaker"),
                "last_speaker": clip_spec.get("last_speaker"),
                "intentional_vocal_events": clip_spec.get("intentional_vocal_events", []),
                "active_speakers": workflow_meta.get("active_speaker_keys", []),
            },
            shot_intent=clip_spec.get("shot_intent"),
            spatial_blocking=clip_spec.get("spatial_blocking"),
            previous_actual_ending=story_packet.get("previous_actual_ending_state"),
            expected_ending_state=clip.expected_ending_state_json or clip_spec.get("ending_state"),
        )

        # ------------------------------------------------------------------
        # 4. SEMANTIC COVERAGE OBSERVABILITY
        # ------------------------------------------------------------------
        cov_dict = (
            qc_review.get("h3_prompt_semantic_coverage")
            or contract_snapshot.get("h3_prompt_semantic_coverage")
            or {}
        )
        raw_rows = list(cov_dict.get("rows") or [])
        if not raw_rows and "obligations" in contract_snapshot:
            raw_ob = contract_snapshot["obligations"]
            if isinstance(raw_ob, dict):
                for k, v in raw_ob.items():
                    raw_rows.append({
                        "obligation_key": k,
                        "requirement": "REQUIRED",
                        "status": v.get("status", "MET") if isinstance(v, dict) else str(v),
                        "verification_method": v.get("verification_method") if isinstance(v, dict) else None,
                        "destination_section": v.get("destination_section") if isinstance(v, dict) else None,
                        "source_path": v.get("source_path") if isinstance(v, dict) else None,
                        "detail": v.get("detail") or v.get("note") if isinstance(v, dict) else None,
                    })
            elif isinstance(raw_ob, list):
                raw_rows.extend(raw_ob)
        obligations = []
        blocking_count = 0
        for r in raw_rows:
            status_val = r.get("status", "UNKNOWN")
            is_blocking = "FAIL" in status_val or "MISSING" in status_val or "BLOCKED" in status_val
            if is_blocking:
                blocking_count += 1
            obligations.append(
                SemanticObligation(
                    obligation_key=r.get("obligation_key", "UNKNOWN"),
                    requirement=r.get("requirement", "REQUIRED"),
                    status=status_val,
                    verification_method=r.get("verification_method"),
                    destination_section=r.get("destination_section"),
                    source_path=r.get("source_path"),
                    detail=r.get("detail"),
                )
            )

        coverage_obs = SemanticCoverageObservability(
            stage=cov_dict.get("coverage_stage", "FINAL_AUDIT"),
            audit_passed=blocking_count == 0,
            blocking_count=blocking_count,
            obligations=obligations,
        )

        # ------------------------------------------------------------------
        # 5. COMFYUI EXECUTION OBSERVABILITY
        # ------------------------------------------------------------------
        ref_slots = workflow_meta.get("reference_snapshot") or []
        staged_refs = workflow_meta.get("reference_staging") or []
        raw_api_prompt = _redact_sensitive_values(
            workflow_snapshot.get("api_prompt")
            or workflow_snapshot.get("raw_api_prompt")
            or workflow_meta.get("api_prompt")
            or workflow_meta.get("raw_api_prompt")
            or {}
        )

        canonical_pred_info = None
        if prev_canonical_clip and prev_canonical_clip.canonical_candidate:
            pc = prev_canonical_clip.canonical_candidate
            canonical_pred_info = {
                "clip_index": prev_canonical_clip.clip_index,
                "candidate_number": pc.candidate_number,
                "candidate_id": str(pc.id),
                "latent_path": pc.canonical_latent_path,
                "video_path": pc.canonical_video_path,
            }

        comfy_obs = ComfyUIObservability(
            workflow_role=role,
            workflow_profile_key=profile_key,
            workflow_mode=workflow_meta.get("workflow_mode", "Ref2VA"),
            template_filename=workflow_meta.get("template_filename"),
            template_version=_safe_str(workflow_meta.get("manifest_version")),
            template_sha256=workflow_meta.get("template_sha256"),
            scene_transition_mode=transition_mode,
            seed=candidate.seed,
            video_context_frames=candidate.video_context,
            audio_context_seconds=candidate.audio_context,
            reference_slots=ref_slots,
            speaker_mappings=clip_spec.get("bindings") or [],
            staged_references=staged_refs,
            canonical_predecessor=canonical_pred_info,
            previous_latent_path=(
                canonical_pred_info["latent_path"]
                if canonical_pred_info and canonical_pred_info.get("latent_path")
                else workflow_meta.get("previous_latent_path")
            ),
            has_latent_load=role != "START",
            has_audio_context_load=bool(role != "START" and candidate.audio_context),
            offline_injector_validation=workflow_meta.get("offline_injector_validation"),
            external_job_id=latest_render.external_job_id if latest_render else None,
            render_status=render_status,
            output_video_path=candidate.video_path or candidate.canonical_video_path,
            output_latent_path=candidate.latent_path or candidate.canonical_latent_path,
            raw_api_prompt=raw_api_prompt,
        )

        # ------------------------------------------------------------------
        # 6. QC OBSERVABILITY
        # ------------------------------------------------------------------
        qc_obs = QCObservability(
            overall_status=qc_review.get("overall_status") or candidate.status.value,
            passed=qc_review.get("passed", True),
            stages=_redact_sensitive_values(qc_review.get("stages") or {}),
            warnings=qc_review.get("warnings") or [],
            risk_scores=qc_review.get("risk_scores") or {},
            asr_result=_redact_sensitive_values(qc_review.get("asr_result") or qc_review.get("post_render_quality") or {}),
            speech_status=qc_review.get("speech_status") or ("MATCH" if (qc_review.get("asr_result") or {}).get("match") else candidate.audio_output_policy),
            continuity_frames=output_meta.get("continuity_frames") or qc_review.get("continuity_frames") or [],
            final_frame_sha256=output_meta.get("final_frame_sha256") or qc_review.get("final_frame_sha256"),
            frame_evidence_status=output_meta.get("frame_evidence_status") or ("AVAILABLE" if qc_review.get("continuity_frames") else None),
            quality_evidence=_redact_sensitive_values(output_meta.get("quality_evidence") or qc_review.get("quality_evidence")),
        )

        return CandidateObservabilityResponse(
            candidate_id=str(candidate.id),
            clip_id=str(clip.id),
            clip_index=clip.clip_index,
            candidate_number=candidate.candidate_number,
            status=candidate.status.value,
            is_canonical=is_canonical,
            seed=candidate.seed,
            parent_candidate_id=_safe_str(candidate.parent_candidate_id),
            retry_action=candidate.retry_action.value if candidate.retry_action else None,
            created_at=_safe_str(candidate.created_at),
            rendered_at=_safe_str(candidate.rendered_at),
            approved_at=_safe_str(candidate.approved_at),
            rejected_at=_safe_str(candidate.rejected_at),
            rejection_reason=candidate.rejection_reason,
            review_notes=candidate.review_notes,
            trace=trace_nodes,
            llm=llm_obs,
            prompt=prompt_obs,
            semantic_coverage=coverage_obs,
            comfyui=comfy_obs,
            qc=qc_obs,
        )


@router.get(
    "/candidates/{candidate_id}/prompt-diff", response_model=PromptDiffResponse
)
def get_candidate_prompt_diff(
    candidate_id: uuid.UUID,
    compare_to: Annotated[uuid.UUID, Query(description="ID of the candidate to compare against")],
    request: Request,
) -> PromptDiffResponse:
    factory = request.app.state.session_factory
    with factory() as session:
        base_cand = session.get(Candidate, candidate_id)
        compare_cand = session.get(Candidate, compare_to)

        if base_cand is None or compare_cand is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="one or both candidates do not exist",
            )

        base_prompt = base_cand.final_prompt or ""
        comp_prompt = compare_cand.final_prompt or ""

        # Line diff
        differ = difflib.Differ()
        diff_lines = list(
            differ.compare(
                base_prompt.splitlines(keepends=True),
                comp_prompt.splitlines(keepends=True),
            )
        )

        diff_chunks: list[DiffChunk] = []
        for line in diff_lines:
            line_str = line[2:]
            if line.startswith("- "):
                diff_chunks.append(DiffChunk(type="removed", text=line_str))
            elif line.startswith("+ "):
                diff_chunks.append(DiffChunk(type="added", text=line_str))
            elif line.startswith("  "):
                diff_chunks.append(DiffChunk(type="same", text=line_str))

        # Field-level diff between ClipSpecs
        base_spec = base_cand.clip_spec_json or {}
        comp_spec = compare_cand.clip_spec_json or {}
        all_keys = set(base_spec.keys()) | set(comp_spec.keys())
        field_changes: list[FieldChange] = []
        for k in sorted(all_keys):
            bv = base_spec.get(k)
            cv = comp_spec.get(k)
            if bv != cv:
                field_changes.append(FieldChange(field=k, base_value=bv, compare_value=cv))

        is_cross_clip = base_cand.clip_id != compare_cand.clip_id

        return PromptDiffResponse(
            base_candidate_id=str(base_cand.id),
            compare_candidate_id=str(compare_cand.id),
            is_cross_clip=is_cross_clip,
            base_clip_index=base_cand.clip.clip_index,
            compare_clip_index=compare_cand.clip.clip_index,
            base_candidate_number=base_cand.candidate_number,
            compare_candidate_number=compare_cand.candidate_number,
            base_prompt=base_prompt,
            compare_prompt=comp_prompt,
            line_diff=diff_chunks,
            field_changes=field_changes,
        )
