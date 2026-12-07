from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import replace
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.core.config import resolve_runtime_first_enabled
from h3_studio.db.models import (
    Beat,
    Candidate,
    Clip,
    Episode,
    PipelineRun,
    PipelineRunEvent,
    PlanningRevision,
    ProductionCommand,
    ReferencePreset,
    RenderJob,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    PlanningRevisionStatus,
    PlanningRevisionType,
    ReferenceSlotKind,
    RenderJobStatus,
    RetryAction,
    SceneTransitionMode,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.llm.errors import LLMProviderError, LLMRuntimeError
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.llm.protocol import LLMCapabilities, LLMHealth
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.h3_prompt_v3.apply import (
    apply_v3_scene_packet_authority,
    expand_v3_references,
    link_planned,
    maybe_apply_v31,
    promote_planned,
    resolve_empty_plate_route,
    uses_v31,
    validate_v3_registry_speaker_graph,
)
from h3_studio.planning.h3_prompt_v3.expansion import (
    expand_clip,
    join_plan,
    resolve_same_scene_continuity,
    turn_plan,
)
from h3_studio.planning.h3_prompt_v3.budget import compiler_owns_timing
from h3_studio.planning.h3_prompt_v3.compiler import V31Error
from h3_studio.planning.critic import ClipCritique
from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.prompt_master import PromptMaster
from h3_studio.planning.quality_gate import ClipQualityGateError
from h3_studio.planning.revision_apply import (
    ActPlanPayload,
    BeatPlanPayload,
    FullStoryPlanPayload,
    RevisionApplyError,
    ScenePlanPayload,
    apply_confirmed_revision,
)
from h3_studio.planning.schemas import (
    ClipSpec,
    ExecutableClipSpec,
    LLMClipProposal,
    LLMDialogueTurn,
    StoryPacket,
)
from h3_studio.planning.service import PlanningService, PlanningServiceError
from h3_studio.planning.system_prompts import (
    CLIP_CRITIC_SYSTEM_PROMPT,
    HIERARCHY_PROPOSAL_SYSTEM_PROMPT,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    prepare_candidate_generation,
    queue_prepared_candidate_generation,
    restore_prepared_candidate_generation,
    revoke_render_authorization,
)
from h3_studio.production.ending_state import (
    build_planned_ending_state,
    ensure_planned_ending_state,
)
from h3_studio.production.episode_resume import (
    EpisodeResumeError,
    actual_ending_state_needs_audit,
    resolve_episode_resume_point,
)
from h3_studio.production.next_target import resolve_next_production_target
from h3_studio.production.production_context import (
    build_candidate_render_preflight,
    build_production_context,
)
from h3_studio.production.production_lease import (
    already_in_progress_response,
    get_active_lease,
    release_episode_production_lease,
    try_claim_episode_production_lease,
)
from h3_studio.production.prompt_compilation import (
    PromptCompilationError,
    PromptCompilerInvariantFailed,
)
from h3_studio.production.reference_authority import (
    ReferenceAuthorityError,
    reference_preset_injections,
    reference_preset_snapshot,
    resolve_effective_reference_preset,
    resolve_reference_preset_source,
    validate_clip_spec_speaker_authority,
)
from h3_studio.production.reference_resolver import (
    ReferenceResolutionError,
    resolve_locked_references,
    validate_locked_speaker_graph,
)
from h3_studio.production.reference_staging import (
    ReferenceStagingError,
    stage_reference_injections,
)
from h3_studio.production.speaker_binding import SpeakerBindingError
from h3_studio.production.workflow_selection import (
    WorkflowSelectionError,
    resolve_candidate_workflow,
)
from h3_studio.story.authoring import record_revision, structure_snapshot
from h3_studio.story.events import replay_story_projection
from h3_studio.story.pacing import evaluate_episode_pacing
from h3_studio.story.packet import (
    build_planner_input_payload,
    build_story_packet_context,
    filter_environment_authority,
    stable_planner_json,
)
from h3_studio.story.progress import resolve_story_position_for_next_clip, resolve_story_progress
from h3_studio.story.schemas import EpisodeBibleDraft
from h3_studio.workflows.errors import (
    WorkflowInjectionError,
    WorkflowLoadError,
    WorkflowManifestError,
)
from h3_studio.workflows.injector import ReferenceInjection, WorkflowInjector
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles


def _empty_plate_injection(plate_ref: Reference) -> ReferenceInjection:
    """Build the single PICTURE slot-1 ReferenceInjection for an empty-scene FL2VA plate."""
    return ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE,
        slot_index=1,
        input_path=plate_ref.managed_path,
        reference_id=str(plate_ref.id),
        reference_version=plate_ref.version,
        checksum=plate_ref.checksum,
        role="EMPTY_PLATE",
    )


class PreparationStage(StrEnum):
    RESOURCE_ACQUIRE = "RESOURCE_ACQUIRE"
    COMFYUI_RELEASE = "COMFYUI_RELEASE"
    LLM_START = "LLM_START"
    LLM_HEALTH_WAIT = "LLM_HEALTH_WAIT"
    STORY_PACKET_BUILD = "STORY_PACKET_BUILD"
    LLM_PLANNING = "LLM_PLANNING"
    CLIP_SPEC_PARSE = "CLIP_SPEC_PARSE"
    QUALITY_VALIDATION = "QUALITY_VALIDATION"
    BOUNDED_REPAIR = "BOUNDED_REPAIR"
    STORY_PACING_AUDIT = "STORY_PACING_AUDIT"
    PROMPT_MASTER = "PROMPT_MASTER"  # deprecated; retained for historical DB rows only
    H3_PROMPT_COMPILE = "H3_PROMPT_COMPILE"
    CANDIDATE_PERSISTENCE = "CANDIDATE_PERSISTENCE"
    RESOURCE_RELEASE = "RESOURCE_RELEASE"
    RENDER_STATE_RESTORE = "RENDER_STATE_RESTORE"
    INSPECTOR_REFRESH = "INSPECTOR_REFRESH"
    RESPONSE_FINALIZATION = "RESPONSE_FINALIZATION"


class PreparationStageError(Exception):
    def __init__(
        self,
        stage: PreparationStage | str,
        error_code: str,
        message: str,
        exc: Exception | None = None,
        *,
        retryable: bool = True,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        self.stage = stage.value if isinstance(stage, PreparationStage) else stage
        self.error_code = error_code
        self.message = message
        self.original_exception = exc
        self.retryable = retryable
        self.evidence = evidence or {}
        super().__init__(message)


router = APIRouter(prefix="/planning", tags=["planning"])
logger = logging.getLogger(__name__)


class PromptPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt_master_version: str
    prompt: str


class ClipSpecRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    spec: ClipSpec
    critique: ClipCritique
    human_feedback: str = Field(default="", max_length=4000)
    # LF2-R4T-F15-G: this standalone preview endpoint has no Beat/Episode
    # context of its own (it's a developer preview tool, not a production
    # submission path -- its response is never itself submitted for
    # render). A caller WITH real Beat context may supply the already-
    # resolved requirement here; the default (None -> OPTIONAL) never
    # blocks a context-free preview.
    speech_requirement: str | None = None


class ClipSpecRepairResponse(PromptPreviewResponse):
    clip_spec: ClipSpec


class ClipPlanResponse(PromptPreviewResponse):
    clip_spec: ClipSpec
    quality_report: dict[str, Any] | None = None
    repair_history: list[dict[str, Any]] | None = None
    planning_evidence: dict[str, Any] | None = None
    dialogue_continuation_plan: dict[str, Any] | None = None
    dialogue_arc_plan: dict[str, Any] | None = None


class AutomaticClipPlanResponse(ClipPlanResponse):
    story_packet: StoryPacket


class PrePlanContextResponse(BaseModel):
    project_name: str
    episode_title: str
    current_act: str | None = None
    current_scene: str | None = None
    current_beat: str | None = None
    remaining_clip_budget: int
    creative_director_context_presence: dict[str, bool]
    active_preset_name: str | None = None
    resolved_workflow_role: str | None = None
    resolved_workflow_profile: str | None = None
    current_canonical_ending: dict[str, Any] | None = None
    precedence_description: list[str]
    authoritative_bindings: list[dict[str, Any]] = Field(default_factory=list)
    planner_input_snapshot_hash: str
    pacing: dict[str, Any] = Field(default_factory=dict)


class CandidateInspectorMetadata(BaseModel):
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    clip_index: int
    candidate_number: int
    status: str
    workflow_role: str | None = None
    workflow_profile_key: str | None = None
    seed: int | None = None

    # Story Position & Authorities
    story_position: dict[str, Any]
    story_authorities: dict[str, Any]
    creative_director_context: dict[str, Any]
    story_packet: dict[str, Any] | None = None

    # ClipSpec & Quality Gate
    clip_spec: dict[str, Any]
    quality_report: dict[str, Any]
    repair_history: list[dict[str, Any]]

    # Resolvers
    speaker_resolutions: list[dict[str, Any]]
    reference_slots: list[dict[str, Any]]

    # Workflow / Continuity
    workflow_continuity: dict[str, Any]
    pacing: dict[str, Any] = Field(default_factory=dict)
    voice_authority: dict[str, Any] = Field(default_factory=dict)
    reference_authority: dict[str, Any] = Field(default_factory=dict)
    audio_contract: dict[str, Any] = Field(default_factory=dict)
    temporal_contract: dict[str, Any] = Field(default_factory=dict)
    output_metadata: dict[str, Any] = Field(default_factory=dict)
    runtime_geometry: dict[str, Any] = Field(default_factory=dict)

    # PromptMaster
    prompt_blocks: list[dict[str, str]]
    final_prompt: str
    prompt_sha256: str

    # Sanitized Injector Preview
    injector_preview: dict[str, Any]
    ready_to_render: bool
    render_preflight: dict[str, Any] | None = None
    production_contract: dict[str, Any] = Field(default_factory=dict)
    coverage_stages: dict[str, Any] = Field(default_factory=dict)
    # F12: actual submitted-graph parity evidence (prompt/reference SHA256
    # re-read from the api graph at injection time and proven to match the
    # request -- see workflows/injector.py:_verify_effective_input).
    comfyui_effective_input: dict[str, Any] = Field(default_factory=dict)
    h3_prompt_provenance: dict[str, Any] = Field(default_factory=dict)


class EpisodePlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    episode_id: uuid.UUID
    packet: StoryPacket


class CandidatePreparationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    clip_id: uuid.UUID
    workflow_profile_id: uuid.UUID | None = None
    spec: ClipSpec
    seed: int = Field(ge=0, le=2**63 - 1)
    output_prefix: str = Field(min_length=1)
    latent_prefix: str = Field(min_length=1)
    references: tuple[ReferenceInjection, ...] = ()
    reference_ids: tuple[uuid.UUID, ...] | None = None
    reference_preset_id: uuid.UUID | None = None
    video_context: int | None = Field(default=None, ge=0)
    audio_context: int | None = Field(default=None, ge=0)
    ref_image_size: str | None = None
    manual_override_json: dict[str, object] = Field(default_factory=dict)
    production_command_key: str | None = Field(default=None, max_length=240)
    dialogue_continuation_plan: dict[str, Any] | None = None
    dialogue_arc_plan: dict[str, Any] | None = None

    @model_validator(mode="after")
    def require_reference_source(self) -> CandidatePreparationRequest:
        provided = sum(
            1
            for item in (self.references, self.reference_ids, self.reference_preset_id)
            if bool(item)
        )
        if provided > 1:
            raise ValueError("provide only one reference source")
        return self


class CandidatePreparationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: uuid.UUID
    render_job_id: uuid.UUID
    clip_id: uuid.UUID
    candidate_number: int
    candidate_status: str
    render_job_status: str
    prompt_master_version: str
    pipeline_run_id: uuid.UUID | None = None


class CandidateSubmissionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: uuid.UUID
    render_job_id: uuid.UUID
    candidate_status: str
    render_job_status: str
    external_job_id: str | None


class EpisodeResumeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    episode_id: uuid.UUID
    next_clip_index: int
    resume_clip_id: uuid.UUID | None
    last_canonical_clip_id: uuid.UUID | None
    last_canonical_candidate_id: uuid.UUID | None
    canonical_latent_path: str | None
    actual_ending_state: dict[str, object]


class EpisodePlanningContextResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    episode_id: uuid.UUID
    episode_number: int
    title: str
    target_runtime_sec: int
    bible: dict[str, object]
    effective_visual_style: str | None = None
    canonical_story_state: dict[str, object]
    next_clip_index: int
    last_canonical_clip_id: uuid.UUID | None
    last_canonical_candidate_id: uuid.UUID | None
    actual_ending_state: dict[str, object]
    ledger: list[dict[str, object]] = Field(default_factory=list)
    memory: dict[str, object] = Field(default_factory=dict)
    clock: dict[str, object] = Field(default_factory=dict)
    pacing: dict[str, object] = Field(default_factory=dict)
    acts: list[dict[str, object]]
    story_packet_context: dict[str, object] = Field(default_factory=dict)


class StoryPacketProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    creative_direction: str = Field(default="", max_length=4000)


class AutoPrepareNextRequest(StoryPacketProposalRequest):
    # Retained only for backwards-compatible clients.  Backend role selection
    # resolves the concrete profile from the Episode workflow set.
    workflow_profile_id: uuid.UUID | None = None
    seed: int = Field(ge=0, le=2**63 - 1)
    # Retained for wire compatibility with older clients.  The backend never
    # uses caller-supplied prefixes; Candidate preparation derives an isolated
    # namespace from the resolved Clip/Candidate IDs.
    output_prefix: str = Field(default="backend-owned", min_length=1)
    latent_prefix: str = Field(default="backend-owned", min_length=1)
    references: tuple[ReferenceInjection, ...] = ()
    reference_ids: tuple[uuid.UUID, ...] | None = None
    reference_preset_id: uuid.UUID | None = None
    video_context: int | None = Field(default=None, ge=0)
    audio_context: int | None = Field(default=None, ge=0)
    ref_image_size: str | None = None
    parent_candidate_id: uuid.UUID | None = None
    retry_action: RetryAction | None = None
    idempotency_key: str = Field(
        default_factory=lambda: str(uuid.uuid4()), min_length=8, max_length=240
    )

    @model_validator(mode="after")
    def require_reference_source(self) -> AutoPrepareNextRequest:
        provided = sum(
            1
            for item in (self.references, self.reference_ids, self.reference_preset_id)
            if bool(item)
        )
        if provided > 1:
            raise ValueError("provide only one reference source")
        return self


class AutoProductionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: uuid.UUID | None
    candidate_id: uuid.UUID | None
    render_submitted: bool
    status: str = "SUBMITTED"


class RetryProductionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: uuid.UUID | None = None
    command_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def require_retry_target(self) -> RetryProductionRequest:
        if self.run_id is None and self.command_id is None:
            raise ValueError("run_id or command_id is required")
        return self


class RewriteProposalRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    instruction: str = Field(default="", max_length=4000)


class PlanningRevisionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    revision_type: PlanningRevisionType
    payload: dict[str, object] = Field(min_length=1)
    source_model: str | None = Field(default=None, min_length=1)
    prompt_version: str | None = Field(default=None, min_length=1)


class PlanningRevisionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    episode_id: uuid.UUID
    revision_number: int
    revision_type: PlanningRevisionType
    status: PlanningRevisionStatus
    payload: dict[str, object]
    source_model: str | None
    prompt_version: str | None
    rejection_reason: str | None
    confirmed_at: datetime | None
    base_story_fingerprint: str | None


class PlanningRevisionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    payload: dict[str, object] = Field(min_length=1)
    expected_base_story_fingerprint: str | None = None


def _story_fingerprint(episode: Episode) -> str:
    value = {
        "bible": episode.bible_json,
        "canonical_story_state": episode.canonical_story_state_json,
        "acts": [
            {
                "sequence_number": act.sequence_number,
                "title": act.title,
                "purpose": act.purpose,
                "scenes": [
                    {
                        "sequence_number": scene.sequence_number,
                        "title": scene.title,
                        "location": scene.location,
                        "purpose": scene.purpose,
                        "beats": [
                            {
                                "sequence_number": beat.sequence_number,
                                "title": beat.title,
                                "trigger": beat.trigger,
                            }
                            for beat in scene.beats
                        ],
                    }
                    for scene in act.scenes
                ],
            }
            for act in episode.acts
        ],
    }
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def _workflow_injector(request: Request) -> WorkflowInjector:
    settings = request.app.state.settings
    return WorkflowInjector(
        WorkflowTemplateLoader(settings.resolved_workflow_template_root),
        ManifestRegistry.load_builtin(),
    )


async def _switch_runtime_if_available(request: Request, mode: RuntimeMode) -> None:
    service = getattr(request.app.state, "runtime_service", None)
    if service is not None and hasattr(service, "switch"):
        await service.switch(mode)


def _merge_arc_segment_performance_direction(
    *, base_actions: str, listener_behavior: str, performance_intent: str,
    segment_subtext: str, relationship_delta_target: str, is_silent_segment: bool,
) -> str:
    """LF2-R4T-F14-G/G-R: a DialogueArc segment carries four distinct
    authored creative-direction fields that all belong in the same
    render-facing performance channel -- ``listener_behavior`` (G),
    ``performance_intent``, segment-level ``subtext``, and
    ``relationship_delta_target`` (G-R architecture decision: these are
    RENDER-FACING for a durable segment, since segments 2+ make zero fresh
    full creative-generation calls and cannot rely on a future LLM to
    "express it through actions" the way a standalone Clip's own top-level
    narrative-annotation fields can). One coherent helper composes them,
    deterministic ordering, exact-duplicate suppression, never overwriting
    camera/ending/dialogue, never converting ``relationship_delta_target``
    into canonical relationship state (it is only ever rendered as this
    segment's own performance-direction prose here -- canonical relationship
    reality is a separate story-authority concern this helper never
    touches).

    A silent segment (no separate authored action prose to merge with)
    still uses the composed direction as the primary actions text; an
    ordinary segment appends it to the segment's own actions.
    """
    parts = [listener_behavior, performance_intent, segment_subtext, relationship_delta_target]
    seen: set[str] = set()
    unique_parts: list[str] = []
    for part in parts:
        if part and part not in seen:
            unique_parts.append(part)
            seen.add(part)
    composed = " ".join(unique_parts)
    if is_silent_segment:
        return composed or base_actions
    if composed:
        return f"{base_actions} {composed}".strip()
    return base_actions


def _build_continuation_segment_clip_spec(
    request: Request, episode_id: uuid.UUID, continuation_segment: Any, packet: StoryPacket,
) -> ExecutableClipSpec:
    """LF2-R4T-F14-D1/D1R: build a full, production-grade ExecutableClipSpec
    for a known dialogue-continuation segment (index > 1) WITHOUT calling the
    LLM.

    Inherits the immediately preceding segment's own APPROVED canonical
    Candidate's story purpose/performance intent/listener behavior/camera
    intent (per this batch's explicit "do not reduce quality to a bare
    speaker+text Clip" requirement) and replaces only the dialogue content
    with this segment's exact, already-planned text -- but, unlike D1's
    original version, routes the result through the same
    execution_contract.compile_llm_proposal() the real LLM path uses,
    instead of re-validating the previous segment's stored (already
    compiler-produced) ExecutableClipSpec payload as a bare ClipSpec. D1R
    closure finding: the stored payload carries compiler-only evidence
    fields (proposal_sha256/compiled_authority_hash/field_provenance) that
    ClipSpec (extra="forbid") rejects, and even when accepted, those hashes
    describe segment N-1's own compiled content, not this segment's --
    reusing them verbatim would satisfy the production-contract's presence
    check with stale, semantically wrong evidence. compile_llm_proposal
    resolves this segment's own bindings/present_subject_keys from the
    packet's live Reference authority (the same authority this Clip's real
    proposal would be resolved against) and stamps fresh, segment-specific
    proposal_sha256/compiled_authority_hash. Entry-state/continuity
    correctness against the actual approved ending remains handled
    downstream by the existing, unchanged ensure_planned_ending_state(spec,
    packet) call.
    """
    from h3_studio.db.models import (
        Candidate,
        DialogueContinuationPlanRecord,
        DialogueContinuationSegmentRecord,
    )
    from h3_studio.production.dialogue_continuation import (
        DialogueContinuationError,
        arc_segment_content,
        continuation_dialogue_turns,
    )
    from h3_studio.production.speech_contract import project_silent_audio

    with request.app.state.session_factory() as session:
        previous_segment = session.scalar(
            select(DialogueContinuationSegmentRecord).where(
                DialogueContinuationSegmentRecord.plan_id == continuation_segment.plan_id,
                DialogueContinuationSegmentRecord.segment_index
                == continuation_segment.segment_index - 1,
            )
        )
        if previous_segment is None or previous_segment.approved_candidate_id is None:
            raise DialogueContinuationError(
                "DIALOGUE_CONTINUATION_PREVIOUS_SEGMENT_NOT_APPROVED"
            )
        previous_candidate = session.get(Candidate, previous_segment.approved_candidate_id)
        if previous_candidate is None or not previous_candidate.clip_spec_json:
            raise DialogueContinuationError("DIALOGUE_CONTINUATION_PREVIOUS_CLIP_SPEC_MISSING")
        base = previous_candidate.clip_spec_json
        plan = session.get(DialogueContinuationPlanRecord, continuation_segment.plan_id)
        # LF2-R4T-F14-D2: a DialogueArc segment carries its own rich creative
        # intent (micro_objective/camera_intent/expected_handoff/etc) and
        # possibly MULTIPLE turns -- a plain D1/D1R single-line continuation
        # (no arc data on the plan) falls back to exactly the single-turn
        # behavior this function had before D2, unchanged.
        arc_segment = arc_segment_content(plan, continuation_segment.segment_index) if plan is not None else None
        turns_payload = continuation_dialogue_turns(continuation_segment, plan=plan)

    llm_turns = tuple(
        LLMDialogueTurn(
            order=int(turn["order"]),
            speaker_key=str(turn["speaker_key"]),
            text=str(turn["text"]),
            speech_rate=turn.get("speech_rate"),
        )
        for turn in turns_payload
    )
    present_keys = tuple(dict.fromkeys(turn.speaker_key for turn in llm_turns))
    # LF2-R4T-F14-Q3: made explicit rather than relying on
    # LLMClipProposal's legacy-inference fallback (which happened to
    # produce the right answer for an empty-turns silent Arc segment, but
    # was never written with that case in mind). A full silent/reaction
    # segment (arc_segment.is_silent) always has zero turns by construction
    # (dialogue_arc.py's model_validator enforces this).
    is_silent_segment = bool((arc_segment or {}).get("is_silent"))
    proposal = LLMClipProposal(
        dialogue_mode="NO_DIALOGUE" if is_silent_segment else "ORDINARY_DIALOGUE",
        purpose=str((arc_segment or {}).get("micro_objective") or base.get("purpose") or "advance"),
        story_intent=str((arc_segment or {}).get("micro_objective") or base.get("story_intent") or "continue the dialogue"),
        style=str(base.get("style") or "cinematic"),
        continuity=str(base.get("continuity") or "continuous"),
        camera=str((arc_segment or {}).get("camera_intent") or base.get("camera") or "medium shot"),
        actions=_merge_arc_segment_performance_direction(
            base_actions=str(base.get("actions") or "Character continues speaking."),
            listener_behavior=str((arc_segment or {}).get("listener_behavior") or "").strip(),
            performance_intent=str((arc_segment or {}).get("performance_intent") or "").strip(),
            segment_subtext=str((arc_segment or {}).get("subtext") or "").strip(),
            relationship_delta_target=str((arc_segment or {}).get("relationship_delta_target") or "").strip(),
            is_silent_segment=is_silent_segment,
        ),
        audio=(
            project_silent_audio(str(base.get("audio") or "ambience"))
            if is_silent_segment
            else str(base.get("audio") or "ambience")
        ),
        ending_state=str((arc_segment or {}).get("expected_handoff") or base.get("ending_state") or "mid-sentence"),
        dialogue_turns=llm_turns,
        subtext=str((arc_segment or {}).get("subtext")) or None if arc_segment else None,
        relationship_change=str((arc_segment or {}).get("relationship_delta_target")) or None if arc_segment else None,
        silent_head_seconds=float(continuation_segment.planned_silent_head_sec or 0.0),
        silent_tail_seconds=float(continuation_segment.planned_silent_tail_sec or 0.0),
        present_subject_keys=present_keys,
    )
    return compile_llm_proposal(proposal, packet)


def _evaluate_shadow_runtime_authority_safely(
    request: Request,
    episode: Episode,
    session: Session,
    resolved_position: Any,
) -> None:
    """LF2-R4T-F14-C1: compute-and-log the shadow runtime-first pacing
    decision alongside the live BeatExecutionPlan. Pure evidence -- logged
    only, never written to the database, never returned to any caller,
    never able to influence resolved_position/production_target_snapshot/
    the Planner payload built afterward in this same request. Any failure
    here is swallowed: shadow evaluation must never affect production
    behavior (see the C1 zero-live-effect invariant)."""
    settings = getattr(request.app.state, "settings", None)
    if settings is None or not getattr(settings, "shadow_runtime_pacing_enabled", False):
        return
    try:
        from h3_studio.story.authority_service import StoryExecutionAuthority
        from h3_studio.story.shadow_runtime_authority import evaluate_shadow_runtime_authority

        beat = session.get(Beat, uuid.UUID(str(resolved_position.beat_id)))
        if beat is None:
            return
        # LF2-R4T-F14-Q3: deliberately legacy here (runtime_first_enabled=
        # False, episode=None) -- this is the ONE documented intentional
        # exception. evaluate_shadow_runtime_authority below computes its
        # own independent shadow recommendation and needs the plain
        # evidence-source plan as its input, not a plan already decided by
        # a second, separate runtime-first invocation.
        live_plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=None, runtime_first_enabled=False
        )
        geometry = dict((episode.settings_json or {}).get("runtime_geometry") or {})
        workflow_role: Literal["START", "CONTINUE"] = (
            "START" if resolved_position.clip_index == 1 else "CONTINUE"
        )
        shadow = evaluate_shadow_runtime_authority(
            episode,
            beat,
            live_plan=live_plan,
            workflow_role=workflow_role,
            start_effective_duration_sec=float(geometry.get("start_effective_duration_sec", 5.166667)),
            continuation_effective_duration_sec=float(
                geometry.get("continuation_effective_duration_sec", 4.25)
            ),
            planning_step_clip_index=resolved_position.clip_index,
            session=session,
        )
        logger.info(
            "shadow_runtime_authority_evaluated",
            extra={"shadow_runtime_authority": shadow.to_dict()},
        )
    except Exception:
        logger.exception("shadow_runtime_authority_evaluation_failed_ignored")


def _runtime_preparation_error(
    exc: Exception,
    runtime_service: Any | None = None,
) -> PreparationStageError:
    if isinstance(exc, LLMRuntimeError):
        detail = exc.message
        if exc.stderr_tail:
            detail = f"{detail}; startup diagnostics: {exc.stderr_tail[-12000:]}"
        evidence = {
            "llm_runtime": (
                dict(runtime_service.llm_startup)
                if runtime_service is not None and hasattr(runtime_service, "llm_startup")
                else {}
            ),
            "exit_code": exc.exit_code,
            "stderr_tail": exc.stderr_tail[-12000:] if exc.stderr_tail else None,
        }
        return PreparationStageError(
            exc.startup_stage,
            exc.error_code,
            detail,
            exc,
            retryable=True,
            evidence=evidence,
        )
    msg = str(exc)
    if "GPU_RESOURCE_" in msg or "GPU memory" in msg:
        return PreparationStageError(
            PreparationStage.RESOURCE_ACQUIRE,
            "RESOURCE_NOT_READY",
            f"GPU resource transition did not reach a safe planning state: {msg}",
            exc,
        )
    if "free_comfy_memory" in msg or "free_memory" in msg:
        return PreparationStageError(
            PreparationStage.COMFYUI_RELEASE,
            "RESOURCE_TRANSITION_FAILED",
            f"Failed to release ComfyUI VRAM: {msg}",
            exc,
        )
    if "failed to respond to health checks" in msg:
        return PreparationStageError(
            PreparationStage.LLM_HEALTH_WAIT,
            "LLM_HEALTH_TIMEOUT",
            f"Local LLM health checks timed out: {msg}",
            exc,
        )
    if "llama-server" in msg or "executable" in msg:
        return PreparationStageError(
            PreparationStage.LLM_START,
            "LLM_START_FAILED",
            f"Failed to start llama-server process: {msg}",
            exc,
        )
    return PreparationStageError(
        PreparationStage.RESOURCE_ACQUIRE,
        "RESOURCE_TRANSITION_FAILED",
        f"Runtime mode transition to LLM failed: {msg}",
        exc,
    )


def _active_llm_provider(request: Request, *, max_retries: int | None = None) -> LlamaCppProvider:
    runtime_service = getattr(request.app.state, "runtime_service", None)
    # Test applications may replace this module's provider with a deterministic
    # fixture. Production always goes through RuntimeService and its persisted
    # application-owned profile.
    if (
        getattr(request.app.state.settings, "environment", None) != "test"
        and runtime_service is not None
        and hasattr(runtime_service, "create_llm_provider")
    ):
        provider = runtime_service.create_llm_provider()
        from typing import cast

        if max_retries is not None:
            provider.max_retries = max_retries
        return cast(LlamaCppProvider, provider)
    settings = request.app.state.settings
    return LlamaCppProvider(
        settings.llm_base_url,
        settings.llm_model_id,
        timeout_sec=settings.llm_timeout_sec,
        max_retries=settings.llm_max_retries if max_retries is None else max_retries,
    )


async def _comfyui_object_info(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    async with ComfyUIClient(
        settings.comfyui_base_url,
        timeout_sec=settings.comfyui_timeout_sec,
    ) as client:
        return await client.object_info_all()


def _start_preparation_run(
    request: Request,
    episode_id: uuid.UUID,
    idempotency_key: str,
) -> PipelineRun:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        existing = session.scalar(
            select(PipelineRun).where(PipelineRun.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing
        run = PipelineRun(
            episode_id=episode_id,
            stage=PreparationStage.RESOURCE_ACQUIRE.value,
            status="RUNNING",
            automation_mode="ASSISTED",
            idempotency_key=idempotency_key,
            started_at=datetime.now(),
        )
        session.add(run)
        session.flush()
        session.add(
            PipelineRunEvent(
                run_id=run.id,
                sequence=1,
                event_type="PREPARATION_STARTED",
                next_status="RUNNING",
                payload_json={"stage": PreparationStage.RESOURCE_ACQUIRE.value},
                actor_type="SYSTEM",
            )
        )
        session.commit()
        session.refresh(run)
        return run


def _record_preparation_stage(
    request: Request,
    run_id: uuid.UUID,
    stage: PreparationStage,
    *,
    event_type: str,
    status_value: str = "RUNNING",
    payload: dict[str, Any] | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    candidate_id: uuid.UUID | None = None,
    evidence: dict[str, Any] | None = None,
) -> None:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        run = session.get(PipelineRun, run_id)
        if run is None:
            return
        previous = run.stage
        run.stage = stage.value
        run.status = status_value
        if candidate_id is not None:
            run.candidate_id = candidate_id
        if evidence is not None:
            run.planning_evidence_json = evidence
        if error_code is not None:
            run.error_code = error_code
        if error_message is not None:
            run.error_message = error_message[:1000]
        if status_value in {"SUCCEEDED", "FAILED"}:
            run.completed_at = datetime.now()
        if status_value == "SUCCEEDED":
            run.last_successful_stage = stage.value
        sequence = (
            session.scalar(
                select(func.max(PipelineRunEvent.sequence)).where(PipelineRunEvent.run_id == run.id)
            )
            or 0
        ) + 1
        session.add(
            PipelineRunEvent(
                run_id=run.id,
                sequence=sequence,
                event_type=event_type,
                previous_status=previous,
                next_status=stage.value,
                payload_json=payload or {},
                actor_type="SYSTEM",
            )
        )
        session.commit()


@router.get("/episodes/{episode_id}/pacing-simulation")
def get_episode_pacing_simulation(episode_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """Return a no-render pacing projection from authored hierarchy and workflow geometry."""
    from h3_studio.story.runtime_budget import simulate_episode_pacing
    from h3_studio.workflows.projection import resolve_workflow_runtime_geometry

    with request.app.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        try:
            profiles = ensure_builtin_workflow_profiles(session, episode.project)
            selection = resolve_candidate_workflow(
                episode.project,
                episode,
                clip_index=1,
                profiles=profiles,
                session=session,
            )
            injector = _workflow_injector(request)
            start = resolve_workflow_runtime_geometry(
                injector.registry.get(selection.profile.key), injector.loader
            )
            continuation = resolve_workflow_runtime_geometry(
                injector.registry.get("h3_continue_voicelock_22_22"),
                injector.loader,
            )
            return simulate_episode_pacing(
                episode,
                start_effective_duration_sec=start.effective_new_duration_sec,
                continuation_effective_duration_sec=continuation.effective_new_duration_sec,
            )
        except (ValueError, KeyError, AttributeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/episodes/{episode_id}/production-feasibility")
def get_episode_production_feasibility(episode_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """LF2-R4T-F15-A: non-blocking VISIBILITY surface, callable before/instead
    of an expensive real /advance attempt.

    Reuses story.runtime_budget.EpisodeRuntimeAllocator (via
    story.feasibility.build_episode_production_feasibility_report) --
    exactly the same authority production/dialogue_continuation.py's real
    DIALOGUE_REPLAN_REQUIRED: EPISODE_RUNTIME_INFEASIBLE check uses -- never a
    second/competing allocator. This route is purely additive: it changes no
    existing endpoint's behavior, and calling it never mutates anything.
    A caller (human operator or future automation) decides what to do with
    HARD_INFEASIBLE / CURRENT_BEAT_EXTENSION_CONSTRAINED; this route itself
    never blocks or auto-stops anything.
    """
    from h3_studio.story.feasibility import (
        build_episode_production_feasibility_report,
        resolve_runtime_geometry,
    )

    with request.app.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        start, continuation = resolve_runtime_geometry(episode)
        try:
            report = build_episode_production_feasibility_report(
                episode,
                start_effective_duration_sec=start,
                continuation_effective_duration_sec=continuation,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return report.to_dict()


@router.get(
    "/episodes/{episode_id}/resume",
    response_model=EpisodeResumeResponse,
)
def episode_resume(
    episode_id: uuid.UUID,
    request: Request,
) -> EpisodeResumeResponse:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        try:
            point = resolve_episode_resume_point(session, episode_id)
        except EpisodeResumeError as exc:
            detail = str(exc)
            code = (
                status.HTTP_404_NOT_FOUND
                if detail == "episode does not exist"
                else status.HTTP_409_CONFLICT
            )
            raise HTTPException(status_code=code, detail=detail) from exc
    return EpisodeResumeResponse(
        episode_id=point.episode_id,
        next_clip_index=point.next_clip_index,
        resume_clip_id=point.resume_clip_id,
        last_canonical_clip_id=point.last_canonical_clip_id,
        last_canonical_candidate_id=point.last_canonical_candidate_id,
        canonical_latent_path=point.canonical_latent_path,
        actual_ending_state=point.actual_ending_state,
    )


@router.get(
    "/episodes/{episode_id}/planning-context",
    response_model=EpisodePlanningContextResponse,
)
def episode_planning_context(
    episode_id: uuid.UUID,
    request: Request,
) -> EpisodePlanningContextResponse:
    """Return the authoritative hierarchy and canonical state for planning."""

    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="episode does not exist",
            )
        try:
            point = resolve_episode_resume_point(session, episode_id)
        except EpisodeResumeError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        acts: list[dict[str, object]] = []
        for act in episode.acts:
            acts.append(
                {
                    "id": str(act.id),
                    "sequence_number": act.sequence_number,
                    "title": act.title,
                    "purpose": act.purpose,
                    "entry_state": act.entry_state_json,
                    "exit_state": act.exit_state_json,
                    "status": act.status.value,
                    "scenes": [
                        {
                            "id": str(scene.id),
                            "sequence_number": scene.sequence_number,
                            "title": scene.title,
                            "location": scene.location,
                            "purpose": scene.purpose,
                            "goal": scene.goal,
                            "conflict": scene.conflict,
                            "entry_state": scene.entry_state_json,
                            "required_exit_state": scene.required_exit_state_json,
                            "status": scene.status.value,
                            "beats": [
                                {
                                    "id": str(beat.id),
                                    "sequence_number": beat.sequence_number,
                                    "title": beat.title,
                                    "entry_state": beat.entry_state_json,
                                    "required_events": beat.required_events_json,
                                    "emotional_change": beat.emotional_change_json,
                                    "exit_state": beat.exit_state_json,
                                    "next_story_pressure": beat.next_story_pressure,
                                    "status": beat.status.value,
                                }
                                for beat in scene.beats
                            ],
                        }
                        for scene in act.scenes
                    ],
                }
            )

        ledger = [
            {
                "clip_index": entry.clip_index,
                "clip_id": str(entry.clip_id),
                "candidate_id": str(entry.candidate_id),
                "actual_ending_state": dict(entry.actual_ending_state_json),
                "first_speaker": entry.first_speaker,
                "last_speaker": entry.last_speaker,
                "context": dict(entry.context_json),
            }
            for entry in episode.story_ledger
        ]
        projection = replay_story_projection(session, episode_id)
        pacing = evaluate_episode_pacing(session, episode_id)
        effective_visual_style = _effective_visual_style(episode)
        story_packet_context = build_story_packet_context(
            episode,
            runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
        )

    return EpisodePlanningContextResponse(
        episode_id=episode.id,
        episode_number=episode.episode_number,
        title=episode.title,
        target_runtime_sec=episode.target_runtime_sec,
        bible=dict(episode.bible_json),
        effective_visual_style=effective_visual_style,
        canonical_story_state=dict(episode.canonical_story_state_json),
        next_clip_index=point.next_clip_index,
        last_canonical_clip_id=point.last_canonical_clip_id,
        last_canonical_candidate_id=point.last_canonical_candidate_id,
        actual_ending_state=point.actual_ending_state,
        ledger=ledger,
        memory=projection.memory.model_dump(mode="json"),
        clock=projection.clock.model_dump(mode="json"),
        pacing=pacing.model_dump(mode="json"),
        acts=acts,
        story_packet_context=story_packet_context,
    )


@router.get("/episodes/{episode_id}/story-packet")
def story_packet_inspector(episode_id: uuid.UUID, request: Request) -> dict[str, object]:
    """Developer-only bounded packet projection used to verify LLM inputs."""
    with request.app.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        return build_story_packet_context(
            episode, runtime_first_enabled=request.app.state.settings.runtime_first_pacing_enabled
        )


@router.get("/episodes/{episode_id}/story-progress")
def story_progress(episode_id: uuid.UUID, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        result = resolve_story_progress(
            episode, runtime_first_enabled=request.app.state.settings.runtime_first_pacing_enabled
        )
        return {
            "status": result.status,
            "act_id": result.act_id,
            "scene_id": result.scene_id,
            "beat_id": result.beat_id,
            "accepted_clip_count": result.accepted_clip_count,
            "remaining_clip_budget": result.remaining_clip_budget,
            "codes": list(result.codes),
            "reasons": list(result.reasons),
        }


def _planning_revision_response(revision: PlanningRevision) -> PlanningRevisionResponse:
    return PlanningRevisionResponse(
        id=revision.id,
        episode_id=revision.episode_id,
        revision_number=revision.revision_number,
        revision_type=revision.revision_type,
        status=revision.status,
        payload=dict(revision.payload_json),
        source_model=revision.source_model,
        prompt_version=revision.prompt_version,
        rejection_reason=revision.rejection_reason,
        confirmed_at=revision.confirmed_at,
        base_story_fingerprint=revision.base_story_fingerprint,
    )


@router.post(
    "/episodes/{episode_id}/revisions",
    response_model=PlanningRevisionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_planning_revision(
    episode_id: uuid.UUID,
    payload: PlanningRevisionCreateRequest,
    request: Request,
) -> PlanningRevisionResponse:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="episode does not exist",
            )
        next_number = (
            max((item.revision_number for item in episode.planning_revisions), default=0) + 1
        )
        revision = PlanningRevision(
            episode=episode,
            revision_number=next_number,
            revision_type=payload.revision_type,
            payload_json=dict(payload.payload),
            source_model=payload.source_model,
            prompt_version=payload.prompt_version,
            base_story_fingerprint=_story_fingerprint(episode),
        )
        session.add(revision)
        session.commit()
        session.refresh(revision)
        return _planning_revision_response(revision)


@router.get(
    "/episodes/{episode_id}/revisions",
    response_model=list[PlanningRevisionResponse],
)
def list_planning_revisions(
    episode_id: uuid.UUID,
    request: Request,
) -> list[PlanningRevisionResponse]:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="episode does not exist",
            )
        return [_planning_revision_response(item) for item in episode.planning_revisions]


async def _propose_hierarchy_revision(
    episode_id: uuid.UUID,
    request: Request,
    *,
    revision_type: PlanningRevisionType,
    schema_model: type[BaseModel],
    context: dict[str, object],
) -> PlanningRevisionResponse:
    try:
        async with _active_llm_provider(request) as provider:
            payload = await PlanningService(provider).propose_structured(
                schema_model,
                context,
                instruction=HIERARCHY_PROPOSAL_SYSTEM_PROMPT,
            )
    except PlanningServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="episode does not exist",
            )
        next_number = (
            max((item.revision_number for item in episode.planning_revisions), default=0) + 1
        )
        revision = PlanningRevision(
            episode=episode,
            revision_number=next_number,
            revision_type=revision_type,
            status=PlanningRevisionStatus.PROPOSED,
            payload_json=payload,
            source_model=_active_llm_provider(request).model_id,
            prompt_version="hierarchy-planner-v1",
            base_story_fingerprint=_story_fingerprint(episode),
        )
        session.add(revision)
        session.commit()
        session.refresh(revision)
        return _planning_revision_response(revision)


@router.post("/episodes/{episode_id}/propose-acts", response_model=PlanningRevisionResponse)
async def propose_acts(episode_id: uuid.UUID, request: Request) -> PlanningRevisionResponse:
    planning_context = episode_planning_context(episode_id, request)
    context = (
        dict(planning_context.story_packet_context)
        if planning_context.story_packet_context
        else planning_context.model_dump(mode="json")
    )
    return await _propose_hierarchy_revision(
        episode_id,
        request,
        revision_type=PlanningRevisionType.ACT_PLAN,
        schema_model=ActPlanPayload,
        context={"layer": "acts", "episode_context": context},
    )


class ScriptIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    raw_script: str = Field(min_length=1, max_length=60000)
    creative_direction: str = Field(default="", max_length=4000)
    auto_expand_turns: bool = True
    dry_run: bool = False


@router.post("/episodes/{episode_id}/ingest-script")
async def ingest_episode_script(
    episode_id: uuid.UUID,
    payload: ScriptIngestRequest,
    request: Request,
) -> dict[str, Any]:
    from h3_studio.planning.script_ingestion import ingest_script_for_episode

    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="episode does not exist",
            )
    try:
        async with _active_llm_provider(request) as provider:
            if hasattr(provider, "generation_defaults"):
                provider.generation_defaults.setdefault("reasoning_mode", "off")
            service = PlanningService(provider)
            with factory() as session:
                episode = session.get(Episode, episode_id)
                assert episode is not None
                return await ingest_script_for_episode(
                    session,
                    episode,
                    service,
                    raw_script=payload.raw_script,
                    creative_direction=payload.creative_direction,
                    auto_expand_turns=payload.auto_expand_turns,
                    dry_run=payload.dry_run,
                )
    except PlanningServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.post("/episodes/{episode_id}/propose-full-story", response_model=PlanningRevisionResponse)
async def propose_full_story(episode_id: uuid.UUID, request: Request) -> PlanningRevisionResponse:
    planning_context = episode_planning_context(episode_id, request)
    context = (
        dict(planning_context.story_packet_context)
        if planning_context.story_packet_context
        else planning_context.model_dump(mode="json")
    )
    return await _propose_hierarchy_revision(
        episode_id,
        request,
        revision_type=PlanningRevisionType.FULL_STORY_PLAN,
        schema_model=FullStoryPlanPayload,
        context={"layer": "full_story_structure", "episode_context": context},
    )


@router.post("/episodes/{episode_id}/propose-bible", response_model=PlanningRevisionResponse)
async def propose_bible(episode_id: uuid.UUID, request: Request) -> PlanningRevisionResponse:
    context = episode_planning_context(episode_id, request).model_dump(mode="json")
    return await _propose_hierarchy_revision(
        episode_id,
        request,
        revision_type=PlanningRevisionType.EPISODE_BIBLE,
        schema_model=EpisodeBibleDraft,
        context={"layer": "episode_bible", "episode_context": context},
    )


@router.post(
    "/episodes/{episode_id}/acts/{act_id}/propose-scenes",
    response_model=PlanningRevisionResponse,
)
async def propose_scenes(
    episode_id: uuid.UUID,
    act_id: uuid.UUID,
    request: Request,
) -> PlanningRevisionResponse:
    context = episode_planning_context(episode_id, request).model_dump(mode="json")
    return await _propose_hierarchy_revision(
        episode_id,
        request,
        revision_type=PlanningRevisionType.SCENE_PLAN,
        schema_model=ScenePlanPayload,
        context={"layer": "scenes", "act_id": str(act_id), "episode_context": context},
    )


@router.post(
    "/episodes/{episode_id}/scenes/{scene_id}/propose-beats",
    response_model=PlanningRevisionResponse,
)
async def propose_beats(
    episode_id: uuid.UUID,
    scene_id: uuid.UUID,
    request: Request,
) -> PlanningRevisionResponse:
    context = episode_planning_context(episode_id, request).model_dump(mode="json")
    return await _propose_hierarchy_revision(
        episode_id,
        request,
        revision_type=PlanningRevisionType.BEAT_PLAN,
        schema_model=BeatPlanPayload,
        context={"layer": "beats", "scene_id": str(scene_id), "episode_context": context},
    )


@router.post(
    "/episodes/{episode_id}/acts/{act_id}/propose-rewrite",
    response_model=PlanningRevisionResponse,
)
async def propose_rewrite_act(
    episode_id: uuid.UUID,
    act_id: uuid.UUID,
    request: Request,
    payload: RewriteProposalRequest,
) -> PlanningRevisionResponse:
    context = episode_planning_context(episode_id, request).model_dump(mode="json")
    return await _propose_hierarchy_revision(
        episode_id,
        request,
        revision_type=PlanningRevisionType.ACT_PLAN,
        schema_model=ActPlanPayload,
        context={
            "layer": "acts",
            "action": "rewrite",
            "act_id": str(act_id),
            "instruction": payload.instruction,
            "episode_context": context,
        },
    )


@router.post(
    "/episodes/{episode_id}/scenes/{scene_id}/propose-rewrite",
    response_model=PlanningRevisionResponse,
)
async def propose_rewrite_scene(
    episode_id: uuid.UUID,
    scene_id: uuid.UUID,
    request: Request,
    payload: RewriteProposalRequest,
) -> PlanningRevisionResponse:
    context = episode_planning_context(episode_id, request).model_dump(mode="json")
    return await _propose_hierarchy_revision(
        episode_id,
        request,
        revision_type=PlanningRevisionType.SCENE_PLAN,
        schema_model=ScenePlanPayload,
        context={
            "layer": "scenes",
            "action": "rewrite",
            "scene_id": str(scene_id),
            "instruction": payload.instruction,
            "episode_context": context,
        },
    )


@router.post(
    "/episodes/{episode_id}/beats/{beat_id}/propose-rewrite",
    response_model=PlanningRevisionResponse,
)
async def propose_rewrite_beat(
    episode_id: uuid.UUID,
    beat_id: uuid.UUID,
    request: Request,
    payload: RewriteProposalRequest,
) -> PlanningRevisionResponse:
    context = episode_planning_context(episode_id, request).model_dump(mode="json")
    return await _propose_hierarchy_revision(
        episode_id,
        request,
        revision_type=PlanningRevisionType.BEAT_PLAN,
        schema_model=BeatPlanPayload,
        context={
            "layer": "beats",
            "action": "rewrite",
            "beat_id": str(beat_id),
            "instruction": payload.instruction,
            "episode_context": context,
        },
    )


@router.patch("/revisions/{revision_id}", response_model=PlanningRevisionResponse)
def update_planning_revision(
    revision_id: uuid.UUID,
    payload: PlanningRevisionUpdateRequest,
    request: Request,
) -> PlanningRevisionResponse:
    with request.app.state.session_factory() as session:
        revision = session.get(PlanningRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="planning revision does not exist")
        if revision.status is not PlanningRevisionStatus.PROPOSED:
            raise HTTPException(status_code=409, detail="only proposed revisions can be edited")
        if (
            payload.expected_base_story_fingerprint
            and payload.expected_base_story_fingerprint != revision.base_story_fingerprint
        ):
            raise HTTPException(status_code=409, detail="proposal changed; reload before editing")
        schema: Any = {
            PlanningRevisionType.EPISODE_BIBLE: EpisodeBibleDraft,
            PlanningRevisionType.ACT_PLAN: ActPlanPayload,
            PlanningRevisionType.SCENE_PLAN: ScenePlanPayload,
            PlanningRevisionType.BEAT_PLAN: BeatPlanPayload,
        }.get(revision.revision_type, BaseModel)
        try:
            validated = schema.model_validate(payload.payload)
        except Exception as exc:
            raise HTTPException(
                status_code=422, detail="planning proposal payload is invalid"
            ) from exc
        revision.payload_json = validated.model_dump(mode="json")
        session.commit()
        session.refresh(revision)
        return _planning_revision_response(revision)


def _transition_planning_revision(
    revision_id: uuid.UUID,
    request: Request,
    *,
    target: PlanningRevisionStatus,
    rejection_reason: str | None = None,
) -> PlanningRevisionResponse:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        revision = session.get(PlanningRevision, revision_id)
        if revision is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="planning revision does not exist",
            )
        if revision.status not in {PlanningRevisionStatus.PROPOSED, target}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="planning revision is already finalized",
            )
        if (
            target is PlanningRevisionStatus.CONFIRMED
            and revision.status is PlanningRevisionStatus.PROPOSED
        ):
            current_fingerprint = _story_fingerprint(revision.episode)
            if (
                revision.base_story_fingerprint
                and revision.base_story_fingerprint != current_fingerprint
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "proposal is stale because canonical story state changed; "
                        "create a new proposal"
                    ),
                )
            pacing = evaluate_episode_pacing(session, revision.episode_id)
            if pacing.status == "BLOCKED":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="pacing watchdog blocked hierarchy confirmation: "
                    + "; ".join(pacing.reasons),
                )
            try:
                before_structure = structure_snapshot(session, revision.episode)
                apply_confirmed_revision(session, revision)
                session.flush()
            except RevisionApplyError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc
            if revision.revision_type in {
                PlanningRevisionType.EPISODE_BIBLE,
                PlanningRevisionType.ACT_PLAN,
                PlanningRevisionType.SCENE_PLAN,
                PlanningRevisionType.BEAT_PLAN,
                PlanningRevisionType.FULL_STORY_PLAN,
            }:
                record_revision(
                    session,
                    revision.episode,
                    change_type=f"{revision.revision_type.value}_CONFIRMED",
                    actor=request.headers.get("x-h3-actor-id") or "desktop-operator",
                    source=request.headers.get("x-h3-source") or "DESKTOP",
                    idempotency_key=f"planning-confirm-{revision.id}",
                    affected_ids=[revision.id],
                    before=before_structure,
                )
        revision.status = target
        revision.rejection_reason = rejection_reason
        revision.confirmed_at = (
            datetime.now() if target is PlanningRevisionStatus.CONFIRMED else None
        )
        session.commit()
        session.refresh(revision)
        return _planning_revision_response(revision)


@router.post("/revisions/{revision_id}/confirm", response_model=PlanningRevisionResponse)
def confirm_planning_revision(revision_id: uuid.UUID, request: Request) -> PlanningRevisionResponse:
    return _transition_planning_revision(
        revision_id,
        request,
        target=PlanningRevisionStatus.CONFIRMED,
    )


class PlanningRevisionRejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reason: str = Field(min_length=1, max_length=4000)


@router.post("/revisions/{revision_id}/reject", response_model=PlanningRevisionResponse)
def reject_planning_revision(
    revision_id: uuid.UUID,
    payload: PlanningRevisionRejectRequest,
    request: Request,
) -> PlanningRevisionResponse:
    return _transition_planning_revision(
        revision_id,
        request,
        target=PlanningRevisionStatus.REJECTED,
        rejection_reason=payload.reason,
    )


@router.post(
    "/episodes/{episode_id}/propose-story-packet",
    response_model=StoryPacket,
)
async def propose_story_packet(
    episode_id: uuid.UUID,
    payload: StoryPacketProposalRequest,
    request: Request,
) -> StoryPacket:
    context = episode_planning_context(episode_id, request).model_dump(mode="json")
    try:
        async with _active_llm_provider(request) as provider:
            return await PlanningService(provider).propose_story_packet(
                context,
                creative_direction=payload.creative_direction,
            )
    except PlanningServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.post(
    "/episodes/{episode_id}/auto-plan-next",
    response_model=AutomaticClipPlanResponse,
)
async def auto_plan_next_clip(
    episode_id: uuid.UUID,
    payload: StoryPacketProposalRequest,
    request: Request,
    *,
    manage_runtime: bool = True,
    preparation_run_id: uuid.UUID | None = None,
) -> AutomaticClipPlanResponse:
    """Propose StoryPacket and ClipSpec from one canonical Episode context."""

    context_response = episode_planning_context(episode_id, request)
    runtime_service = getattr(request.app.state, "runtime_service", None)
    pacing_payload = context_response.pacing
    if pacing_payload.get("status") == "BLOCKED":
        reasons = pacing_payload.get("reasons", [])
        detail = (
            "; ".join(str(reason) for reason in reasons)
            if isinstance(reasons, list)
            else "story pacing violation"
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="pacing watchdog blocked automatic planning: " + detail,
        )
    context = (
        dict(context_response.story_packet_context)
        if context_response.story_packet_context
        else context_response.model_dump(mode="json")
    )
    # LF2-R4T-F14-D1: detect an already-persisted, still-CURRENT dialogue
    # continuation segment for the Clip about to be prepared BEFORE any
    # runtime switch or LLM provider construction -- not just before the
    # generate() call. Constructing the provider still attempts a real
    # connection; a known continuation segment's text is already exact,
    # immutable authority (materialize_dialogue_continuation), so this
    # avoids that connection attempt entirely, not merely the generate()
    # call downstream of it. See production/dialogue_continuation.py for
    # the durable state machine this reuses unmodified.
    continuation_segment = None
    try:
        with request.app.state.session_factory() as continuation_session:
            from h3_studio.db.models import Clip, DialogueContinuationSegmentRecord

            continuation_segment = continuation_session.scalar(
                select(DialogueContinuationSegmentRecord)
                .join(Clip, Clip.id == DialogueContinuationSegmentRecord.clip_id)
                .where(
                    DialogueContinuationSegmentRecord.episode_id == episode_id,
                    DialogueContinuationSegmentRecord.status == "CURRENT",
                    Clip.clip_index == context_response.next_clip_index,
                )
            )
            if continuation_segment is None:
                from h3_studio.db.models import DialogueContinuationPlanRecord

                active_plan = continuation_session.scalar(
                    select(DialogueContinuationPlanRecord).where(
                        DialogueContinuationPlanRecord.episode_id == episode_id,
                        DialogueContinuationPlanRecord.status == "ACTIVE",
                    )
                )
                if active_plan is not None and active_plan.current_segment_index > 1:
                    cur_seg = continuation_session.scalar(
                        select(DialogueContinuationSegmentRecord).where(
                            DialogueContinuationSegmentRecord.plan_id == active_plan.id,
                            DialogueContinuationSegmentRecord.segment_index == active_plan.current_segment_index,
                            DialogueContinuationSegmentRecord.status == "CURRENT",
                        )
                    )
                    if cur_seg is not None:
                        prev_seg = continuation_session.scalar(
                            select(DialogueContinuationSegmentRecord).where(
                                DialogueContinuationSegmentRecord.plan_id == active_plan.id,
                                DialogueContinuationSegmentRecord.segment_index == cur_seg.segment_index - 1,
                            )
                        )
                        if prev_seg is not None and prev_seg.clip_id is not None:
                            prev_clip = continuation_session.get(Clip, prev_seg.clip_id)
                            if prev_clip is not None and prev_clip.clip_index + 1 == context_response.next_clip_index:
                                from h3_studio.production.dialogue_continuation import (
                                    materialize_next_continuation_clip,
                                )

                                materialize_next_continuation_clip(
                                    continuation_session,
                                    current_clip=prev_clip,
                                    segment=cur_seg,
                                )
                                continuation_session.commit()
                                continuation_segment = cur_seg
    except OperationalError as exc:
        # A legacy test/import database may predate M2.  The continuation
        # feature is optional for that database; normal migrated production
        # databases always have the table and therefore do not take this path.
        if "dialogue_continuation_segments" not in str(exc):
            raise
    # Segment 1 always comes from a real LLM proposal split by
    # materialize_dialogue_continuation (candidate_adapter already handles
    # that path). Only segment 2+ -- whose entire ClipSpec would otherwise
    # need a fresh LLM call merely to restate already-known dialogue --
    # short-circuits here.
    is_continuation_shortcut = (
        continuation_segment is not None and continuation_segment.segment_index > 1
    )

    service: PlanningService | None = None
    try:
        if preparation_run_id is not None:
            _record_preparation_stage(
                request,
                preparation_run_id,
                PreparationStage.STORY_PACKET_BUILD,
                event_type="STORY_PACKET_BUILD_STARTED",
            )
        # 100% deterministic backend assembly: 直接從 context 載入 StoryPacket, 完全不調用 LLM
        packet = StoryPacket.model_validate(context)
        if context_response.actual_ending_state:
            packet = packet.model_copy(update={"entry_state": context_response.actual_ending_state})
        if preparation_run_id is not None:
            _record_preparation_stage(
                request,
                preparation_run_id,
                PreparationStage.STORY_PACKET_BUILD,
                event_type="STORY_PACKET_BUILD_COMPLETED",
                status_value="RUNNING",
            )
    except Exception as exc:
        raise PreparationStageError(
            "STORY_PACKET_BUILD",
            "STORY_PACKET_FAILED",
            f"Failed to build story planning packet: {exc}",
            exc,
        ) from exc

    spec: ClipSpec
    if is_continuation_shortcut:
        assert continuation_segment is not None
        spec = _build_continuation_segment_clip_spec(request, episode_id, continuation_segment, packet)
        if preparation_run_id is not None:
            _record_preparation_stage(
                request,
                preparation_run_id,
                PreparationStage.LLM_PLANNING,
                event_type="LLM_PLANNING_SKIPPED_CONTINUATION_SEGMENT",
                status_value="RUNNING",
                payload={"segment_index": continuation_segment.segment_index},
            )
        quality_report = None
        repair_history = None
    else:
        if manage_runtime:
            try:
                await _switch_runtime_if_available(request, RuntimeMode.LLM)
            except Exception as exc:
                raise _runtime_preparation_error(exc, runtime_service) from exc
        try:
            try:
                provider = _active_llm_provider(request)
                await provider.__aenter__()
            except Exception as exc:
                raise PreparationStageError(
                    PreparationStage.LLM_HEALTH_WAIT,
                    "LLM_HEALTH_TIMEOUT",
                    f"Could not connect to local LLM provider endpoint: {exc}",
                    exc,
                ) from exc

            try:
                service = PlanningService(
                    provider,
                    two_stage_dialogue_planning_enabled=getattr(
                        request.app.state.settings, "two_stage_dialogue_planning_enabled", True
                    ),
                )
                try:
                    if preparation_run_id is not None:
                        _record_preparation_stage(
                            request,
                            preparation_run_id,
                            PreparationStage.LLM_PLANNING,
                            event_type="LLM_PLANNING_STARTED",
                        )
                    spec = await service.plan_active(
                        packet, creative_direction=payload.creative_direction
                    )
                    # A persisted continuation segment is exact dialogue
                    # authority.  Creative planning may stage the action,
                    # but it cannot rewrite, merge, or reorder the segment
                    # text. This remains a defensive overwrite for segment 1
                    # (whose text the LLM DID just propose and which
                    # candidate_adapter's split may adjust downstream) --
                    # segment 2+ never reaches this branch at all.
                    if continuation_segment is not None:
                        from h3_studio.production.speaker_binding import DialogueTurn

                        exact_turn = DialogueTurn(
                            order=1,
                            speaker_key=str((continuation_segment.speaker_sequence_json or [""])[0]),
                            text=continuation_segment.dialogue_text,
                        )
                        spec = spec.model_copy(
                            update={
                                "dialogue_turns": (exact_turn,),
                                "first_speaker": exact_turn.speaker_key,
                                "last_speaker": exact_turn.speaker_key,
                            }
                        )
                except PlanningServiceError as exc:
                    msg = str(exc)
                    # PlanningService owns the bounded repair state.  Do not
                    # infer the phase from an exception's prose: the evidence is
                    # the authoritative signal and is also persisted for the
                    # failure inspector.
                    evidence = exc.evidence
                    attempts = evidence.get("attempts", []) if evidence else []
                    if len(attempts) > 1 or (attempts and attempts[0].get("critique") is not None):
                        raise PreparationStageError(
                            "BOUNDED_REPAIR",
                            "REPAIR_EXHAUSTED",
                            f"Bounded repair could not resolve blocking validation issues: {msg}",
                            exc,
                            evidence=exc.evidence,
                        ) from exc
                    else:
                        raise PreparationStageError(
                            "LLM_PLANNING",
                            "LLM_PROVIDER_FAILED",
                            f"Local LLM planning provider failed: {msg}",
                            exc,
                            evidence=exc.evidence,
                        ) from exc
                except ClipQualityGateError as exc:
                    raise PreparationStageError(
                        "QUALITY_VALIDATION",
                        "CLIP_SPEC_INVALID",
                        f"ClipSpec failed validation check: {exc}",
                        exc,
                    ) from exc
                except Exception as exc:
                    raise PreparationStageError(
                        "CLIP_SPEC_PARSE",
                        "CLIP_SPEC_INVALID",
                        f"Failed to parse LLM response into ClipSpec: {exc}",
                        exc,
                    ) from exc

                quality_report = getattr(spec, "_quality_report", None)
                repair_history = getattr(spec, "_repair_history", None)
                if preparation_run_id is not None:
                    _record_preparation_stage(
                        request,
                        preparation_run_id,
                        PreparationStage.QUALITY_VALIDATION,
                        event_type="QUALITY_VALIDATION_COMPLETED",
                        status_value="RUNNING",
                        payload={"repair_attempts": len(repair_history or [])},
                    )
            finally:
                await provider.__aexit__(None, None, None)

        except PreparationStageError:
            raise
        except Exception as exc:
            raise PreparationStageError(
                "LLM_PLANNING",
                "LLM_PROVIDER_FAILED",
                f"Uncaught exception during planning loop: {exc}",
                exc,
            ) from exc
        finally:
            import contextlib

            if manage_runtime:
                with contextlib.suppress(Exception):
                    await _switch_runtime_if_available(request, RuntimeMode.RENDER)

    spec = ensure_planned_ending_state(spec, packet)
    if continuation_segment is not None:
        # Candidate preparation must not replan an already materialized,
        # immutable continuation segment merely because its local speech
        # occupancy is low. The segment's exact text and target geometry are
        # the durable continuation authority; the pre-freeze envelope gate
        # applies to newly authored targets.
        object.__setattr__(spec, "_frozen_continuation_segment", True)

    planning_evidence = dict(getattr(service, "last_planning_evidence", None) or {})
    packet_json = packet.model_dump(mode="json")
    planner_payload = build_planner_input_payload(packet)
    packet_text = stable_planner_json(planner_payload)
    planning_evidence["planner_input"] = _planner_input_evidence(planner_payload, packet_text)
    planning_evidence["planner_input"]["full_story_packet_sha256"] = hashlib.sha256(
        json.dumps(packet_json, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()

    master = PromptMaster()
    return AutomaticClipPlanResponse(
        story_packet=packet,
        clip_spec=spec,
        prompt_master_version=master.version,
        prompt=master.format(spec),
        quality_report=quality_report,
        repair_history=repair_history,
        planning_evidence=planning_evidence,
        dialogue_continuation_plan=getattr(spec, "_dialogue_split_plan", None),
        dialogue_arc_plan=getattr(spec, "_dialogue_arc_plan", None),
    )


def _planner_input_evidence(packet: dict[str, Any], serialized: str) -> dict[str, Any]:
    """Return safe, deterministic provenance for the actual planner payload.

    This intentionally records measurements and hashes, not model reasoning or
    the full request a second time.  The packet itself remains the immutable
    planning evidence stored by the PipelineRun/Candidate path.
    """
    encoded = serialized.encode("utf-8")
    sections: dict[str, dict[str, int | str]] = {}
    for key, value in sorted(packet.items()):
        section_text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        section_bytes = section_text.encode("utf-8")
        sections[key] = {
            "characters": len(section_text),
            "bytes": len(section_bytes),
            "estimated_tokens": max(1, (len(section_bytes) + 3) // 4),
            "sha256": hashlib.sha256(section_bytes).hexdigest(),
        }
    return {
        "payload_sha256": hashlib.sha256(encoded).hexdigest(),
        "characters": len(serialized),
        "bytes": len(encoded),
        "estimated_tokens": max(1, (len(encoded) + 3) // 4),
        "sections": sections,
    }


def _effective_visual_style(episode: Episode) -> str | None:
    """Resolve the production style before accepting creative LLM data."""
    episode_settings = dict(episode.settings_json or {})
    project_settings = dict(episode.project.settings_json or {})
    for settings in (episode_settings, project_settings, dict(episode.bible_json or {})):
        for key in ("visual_style", "style"):
            value = settings.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


@router.post(
    "/episodes/{episode_id}/auto-prepare-next",
    response_model=CandidatePreparationResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def auto_prepare_next_candidate(
    episode_id: uuid.UUID,
    payload: AutoPrepareNextRequest,
    request: Request,
) -> CandidatePreparationResponse:
    """Plan the next Clip and prepare, but do not submit or approve it."""
    runtime_service = getattr(request.app.state, "runtime_service", None)
    preparation_run = _start_preparation_run(request, episode_id, payload.idempotency_key)
    preparation_run_id = preparation_run.id
    # LF2-R4T-F13: single-flight production-work ownership. A manual retry
    # racing an automatic Phase B regeneration for the same Episode must
    # never both reach the LLM/render runtime -- the loser observes the
    # winner's lease instead of starting a second request. See
    # production/production_lease.py for the full rationale (this backend
    # tracks in-flight work via two separate tables, so the lease token is
    # kind-tagged).
    with request.app.state.session_factory() as lease_session:
        claimed = try_claim_episode_production_lease(
            lease_session,
            episode_id=episode_id,
            command_id=preparation_run_id,
            kind="PIPELINE_RUN",
        )
        if not claimed:
            lease = get_active_lease(lease_session, episode_id=episode_id)
            lease_session.commit()
            if lease is not None and lease.command_id != preparation_run_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=already_in_progress_response(lease),
                )
        else:
            lease_session.commit()
    resolved_position: Any | None = None
    production_target_snapshot: dict[str, Any] | None = None

    # 獲取初始資源狀態
    resource_state_before = "UNKNOWN"
    runtime_acquired = False
    if runtime_service is not None:
        try:
            st = await runtime_service.status()
            resource_state_before = st.state
        except Exception:
            pass

    try:
        # Keep the planning lease for the complete prepare transaction.  The
        # previous implementation released it inside auto_plan_next_clip and
        # then attempted preparation with a different database/runtime phase.
        try:
            _record_preparation_stage(
                request,
                preparation_run_id,
                PreparationStage.RESOURCE_ACQUIRE,
                event_type="RESOURCE_ACQUIRE_STARTED",
            )
            await _switch_runtime_if_available(request, RuntimeMode.LLM)
            runtime_acquired = runtime_service is not None
            _record_preparation_stage(
                request,
                preparation_run_id,
                PreparationStage.RESOURCE_ACQUIRE,
                event_type="RESOURCE_ACQUIRE_COMPLETED",
            )
        except Exception as exc:
            raise _runtime_preparation_error(exc, runtime_service) from exc

        # 1. STORY_PACING_AUDIT
        try:
            with request.app.state.session_factory() as audit_session:
                audit_point = resolve_episode_resume_point(audit_session, episode_id)
                episode_for_position = audit_session.get(Episode, episode_id)
                if episode_for_position is None:
                    raise PreparationStageError(
                        PreparationStage.STORY_PACING_AUDIT,
                        "EPISODE_NOT_FOUND",
                        "Episode does not exist.",
                    )
                try:
                    _runtime_first_enabled = request.app.state.settings.runtime_first_pacing_enabled
                    target = resolve_next_production_target(
                        audit_session,
                        episode_id,
                        project_id=episode_for_position.project_id,
                        runtime_first_enabled=_runtime_first_enabled,
                    )
                    production_target_snapshot = target.snapshot()
                    resolved_position = resolve_story_position_for_next_clip(
                        episode_for_position,
                        runtime_first_enabled=_runtime_first_enabled,
                    )
                    _evaluate_shadow_runtime_authority_safely(
                        request, episode_for_position, audit_session, resolved_position
                    )
                except ValueError as exc:
                    raise PreparationStageError(
                        PreparationStage.STORY_PACING_AUDIT,
                        str(exc),
                        "The next Clip has no authoritative Act, Scene and Beat position.",
                    ) from exc
                if actual_ending_state_needs_audit(audit_point.actual_ending_state):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            "approved actual ending state requires human audit before continuation"
                        ),
                    )
        except HTTPException:
            raise
        except Exception as exc:
            raise PreparationStageError(
                PreparationStage.STORY_PACING_AUDIT,
                "STORY_PACING_FAILED",
                f"Failed during pacing/ending state audit check: {exc}",
                exc,
            ) from exc

        # 2. PLANNING & REPAIR LOOP (由 auto_plan_next_clip 自身包裝拋出對應階段)
        planned = await auto_plan_next_clip(
            episode_id,
            StoryPacketProposalRequest(creative_direction=payload.creative_direction),
            request,
            manage_runtime=False,
            preparation_run_id=preparation_run_id,
        )

        # 3. CANDIDATE_PERSISTENCE 階段
        factory: sessionmaker[Session] = request.app.state.session_factory
        try:
            with factory() as session:
                episode = session.get(Episode, episode_id)
                if episode is None:
                    raise CandidateGenerationError("episode does not exist")
                point = resolve_episode_resume_point(session, episode_id)
                clip = (
                    session.get(Clip, point.resume_clip_id)
                    if point.resume_clip_id is not None
                    else None
                )
                if clip is None:
                    if resolved_position is None:
                        raise CandidateGenerationError("STORY_POSITION_UNRESOLVED")
                    clip = Clip(
                        episode=episode,
                        clip_index=resolved_position.clip_index,
                        act_id=uuid.UUID(resolved_position.act_id),
                        scene_id=uuid.UUID(resolved_position.scene_id),
                        beat_id=uuid.UUID(resolved_position.beat_id),
                        status=ClipStatus.PROMPT_READY,
                        previous_canonical_clip_id=point.last_canonical_clip_id,
                        purpose=planned.clip_spec.purpose,
                        expected_ending_state_json=build_planned_ending_state(
                            planned.clip_spec, planned.story_packet
                        ),
                        expected_first_speaker=planned.clip_spec.first_speaker,
                        expected_last_speaker=planned.clip_spec.last_speaker,
                        planning_snapshot_json={
                            "production_target": production_target_snapshot or {},
                            "story_position": {
                                "act_id": resolved_position.act_id,
                                "scene_id": resolved_position.scene_id,
                                "beat_id": resolved_position.beat_id,
                                "clip_index": resolved_position.clip_index,
                                "beat_clip_number": resolved_position.beat_clip_number,
                                "accepted_clip_count": resolved_position.accepted_clip_count,
                                "required_events_satisfied": list(
                                    resolved_position.required_events_satisfied
                                ),
                                "required_events_remaining": list(
                                    resolved_position.required_events_remaining
                                ),
                                "status": resolved_position.status,
                            }
                        },
                    )
                    session.add(clip)
                    session.flush()
                elif clip.act_id is None or clip.scene_id is None or clip.beat_id is None:
                    raise CandidateGenerationError(
                        "STORY_POSITION_UNRESOLVED: existing Clip lacks Act, Scene or Beat"
                    )

                # Resolve the preflight from this same transaction.  Calling
                # the HTTP route here opened a second Session and could not
                # see a newly flushed Clip before this transaction committed.
                runtime_payload: dict[str, Any] = {}
                if runtime_service is not None:
                    runtime = await runtime_service.status()
                    runtime_payload = {
                        "llm_available": runtime.llm_available,
                        "comfyui_available": runtime.comfyui_available,
                        "mode": runtime.mode.value,
                        "switching": runtime.switching,
                        "llm_ownership": runtime.llm_ownership,
                        "comfyui_ownership": runtime.comfyui_ownership,
                    }
                context = build_production_context(
                    session,
                    episode_id,
                    runtime=runtime_payload,
                    application_settings=request.app.state.settings,
                )
                blocked_checks = [
                    item
                    for item in context["preflight"]["checks"]
                    if item["status"] in {"BLOCKED", "ERROR"}
                ]
                if blocked_checks:
                    blocked = [str(c["label"]) for c in blocked_checks]
                    raise CandidateGenerationError(
                        "Candidate preparation is blocked by preflight checks: "
                        + ", ".join(blocked)
                    )

                profiles = ensure_builtin_workflow_profiles(session, episode.project)
                selection = resolve_candidate_workflow(
                    episode.project,
                    episode,
                    clip_index=clip.clip_index,
                    profiles=profiles,
                    session=session,
                    retry_action=payload.retry_action,
                    scene_transition_mode=planned.story_packet.scene_transition_authority,
                )
                profile = selection.profile
                preset = None
                reference_preset_id = payload.reference_preset_id
                if reference_preset_id is not None:
                    preset = session.get(ReferencePreset, reference_preset_id)
                    if preset is None or preset.project_id != episode.project_id:
                        raise ReferenceAuthorityError("reference preset does not belong to project")
                    effective_preset = resolve_effective_reference_preset(
                        session, episode.project_id, episode=episode
                    )
                    if preset.id != effective_preset.id:
                        raise ReferenceAuthorityError(
                            "REFERENCE_AUTHORITY_SCOPE_MISMATCH: production uses the episode/project effective preset"
                        )
                elif payload.reference_ids is None and not payload.references:
                    preset = resolve_effective_reference_preset(
                        session, episode.project_id, episode=episode
                    )
                    reference_preset_id = preset.id
                if preset is not None:
                    references = reference_preset_injections(session, preset)
                elif payload.reference_ids is not None:
                    references = resolve_locked_references(
                        session,
                        project_id=episode.project_id,
                        workflow_profile_id=profile.id,
                        reference_ids=payload.reference_ids,
                    )
                else:
                    references = payload.references

                # Prompt compilation (H3_PROMPT_COMPILE) and quality-gate
                # re-validation happen inside build_candidate_generation_request.
                # Classify their failures distinctly from real DB/Clip
                # persistence work below -- neither touches the database, so
                # neither may fall through to the generic persistence handler.
                # Ordering matters: PromptCompilerInvariantFailed is a subclass
                # of PromptCompilationError and must be caught first.
                try:
                    session.flush()
                    turn_spec = planned.clip_spec
                    expand_clip(session, clip, planned.clip_spec.model_dump(mode="json"))
                    stored = turn_plan(session, clip.id) if uses_v31(session, clip.id) else None
                    joined_role, joined_context = join_plan(session, stored)
                    joined_role, joined_context, planned.story_packet = resolve_same_scene_continuity(
                        session,
                        clip,
                        stored.spec_json if stored is not None else planned.clip_spec.model_dump(mode="json"),
                        planned.story_packet,
                        joined_role,
                        joined_context,
                    )
                    effective_role = selection.role
                    empty_plate_match = (
                        resolve_empty_plate_route(
                            session,
                            clip,
                            turn_spec.model_dump(mode="json") if stored is not None else planned.clip_spec.model_dump(mode="json"),
                            settings=request.app.state.settings,
                        )
                        if uses_v31(session, clip.id)
                        else None
                    )
                    if empty_plate_match is not None:
                        plate_profile, plate_ref = empty_plate_match
                        profile = plate_profile
                        effective_role = WorkflowRole.START
                        joined_role = "START"
                        joined_context = None
                        planned.story_packet = planned.story_packet.model_copy(
                            update={"scene_transition_authority": SceneTransitionMode.NEW_SCENE_REESTABLISH}
                        )
                        references = (_empty_plate_injection(plate_ref),)
                    if joined_role == "START":
                        planned.story_packet = planned.story_packet.model_copy(
                            update={"scene_transition_authority": SceneTransitionMode.NEW_SCENE_REESTABLISH})
                    if stored is not None:
                        turn_spec = ClipSpec.model_validate(stored.spec_json)
                        clip.expected_first_speaker, clip.expected_last_speaker = turn_spec.first_speaker, turn_spec.last_speaker
                    if empty_plate_match is None and joined_role == "START":
                        selection = resolve_candidate_workflow(
                            episode.project, episode, clip_index=clip.clip_index, profiles=profiles, session=session,
                            scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH)
                        profile = selection.profile
                        effective_role = selection.role
                    elif empty_plate_match is None and joined_role == "SPEAKER_FIX":
                        selection = resolve_candidate_workflow(
                            episode.project, episode, clip_index=clip.clip_index, profiles=profiles, session=session,
                            retry_action=RetryAction.SPEAKER_FIX_5CTX)
                        profile = selection.profile
                        effective_role = selection.role
                    with compiler_owns_timing(uses_v31(session, clip.id)):
                        generation_request = await build_candidate_generation_request(
                            clip_id=clip.id,
                            workflow_profile_id=profile.id,
                            spec=turn_spec,
                            seed=payload.seed,
                            output_prefix=payload.output_prefix,
                            latent_prefix=payload.latent_prefix,
                            references=references,
                            video_context=payload.video_context or joined_context,
                            audio_context=payload.audio_context,
                            ref_image_size=payload.ref_image_size,
                            workflow_set_key=selection.workflow_set.key,
                            workflow_role=effective_role,
                            reference_preset_id=reference_preset_id,
                            parent_candidate_id=payload.parent_candidate_id,
                            retry_action=payload.retry_action,
                            creative_context_provenance=planned.story_packet.creative_context_provenance,
                            packet=planned.story_packet,
                            quality_report=planned.quality_report,
                            repair_history=planned.repair_history,
                            production_command_key=payload.idempotency_key,
                            dialogue_continuation_plan=planned.dialogue_continuation_plan,
                            dialogue_arc_plan=planned.dialogue_arc_plan,
                            scene_transition_mode=(SceneTransitionMode.NEW_SCENE_REESTABLISH if joined_role == "START"
                                                   else planned.story_packet.scene_transition_authority),
                        )
                except PromptCompilerInvariantFailed as exc:
                    raise PreparationStageError(
                        PreparationStage.H3_PROMPT_COMPILE,
                        exc.code,
                        f"H3 prompt compilation failed deterministically twice (no data persisted): {exc}",
                        exc,
                        retryable=False,
                    ) from exc
                except PromptCompilationError as exc:
                    raise PreparationStageError(
                        PreparationStage.H3_PROMPT_COMPILE,
                        exc.code,
                        f"H3 prompt compilation failed (no data persisted): {exc}",
                        exc,
                        retryable=True,
                    ) from exc
                except ClipQualityGateError as exc:
                    raise PreparationStageError(
                        PreparationStage.QUALITY_VALIDATION,
                        "CLIP_QUALITY_GATE_FAILED",
                        str(exc),
                        exc,
                        retryable=True,
                    ) from exc

                try:
                    generation_request = maybe_apply_v31(session, generation_request)
                    if joined_role == "SPEAKER_FIX":
                        generation_request = replace(generation_request, retry_action=RetryAction.SPEAKER_FIX_5CTX)
                except V31Error as exc:
                    raise PreparationStageError(
                        PreparationStage.H3_PROMPT_COMPILE, exc.code, str(exc), exc, retryable=False
                    ) from exc

                try:
                    staged = stage_reference_injections(
                        session,
                        generation_request.references,
                        project_root=request.app.state.settings.resolved_project_root,
                        input_root=request.app.state.settings.comfyui_input_root,
                    )
                except ReferenceStagingError as exc:
                    raise PreparationStageError(
                        "CANDIDATE_PERSISTENCE",
                        "REFERENCE_STAGING_FAILED",
                        f"Reference staging failed: {exc}",
                        exc,
                    ) from exc
                generation_request = replace(
                    generation_request,
                    references=staged.references,
                    reference_staging_json={
                        "required": len(staged.records),
                        "staged": len(staged.records),
                        "ready": staged.ready,
                        "references": list(staged.records),
                    },
                )

                if preset is not None:
                    validate_clip_spec_speaker_authority(session, preset, planned.clip_spec)
                else:
                    validate_locked_speaker_graph(
                        session,
                        project_id=episode.project_id,
                        workflow_profile_id=profile.id,
                        spec=planned.clip_spec,
                        references=references,
                    )

                prepared = prepare_candidate_generation(
                    session,
                    _workflow_injector(request),
                    generation_request,
                    object_info=await _comfyui_object_info(request),
                    input_root=request.app.state.settings.comfyui_input_root,
                )
                response = CandidatePreparationResponse(
                    candidate_id=prepared.candidate.id,
                    render_job_id=prepared.render_job.id,
                    clip_id=prepared.candidate.clip_id,
                    candidate_number=prepared.candidate.candidate_number,
                    candidate_status=prepared.candidate.status.value,
                    render_job_status=prepared.render_job.status.value,
                    prompt_master_version=(
                        prepared.candidate.prompt_master_version or PromptMaster.version
                    ),
                    pipeline_run_id=preparation_run_id,
                )
                if runtime_acquired:
                    try:
                        await _switch_runtime_if_available(request, RuntimeMode.RENDER)
                        runtime_acquired = False
                    except Exception as exc:
                        raise PreparationStageError(
                            PreparationStage.RENDER_STATE_RESTORE,
                            "RESOURCE_RESTORE_FAILED",
                            f"Candidate prepared, but render runtime restore failed: {exc}",
                            exc,
                        ) from exc
                _record_preparation_stage(
                    request,
                    preparation_run_id,
                    PreparationStage.RESPONSE_FINALIZATION,
                    event_type="PREPARATION_COMPLETED",
                    status_value="SUCCEEDED",
                    candidate_id=prepared.candidate.id,
                    payload={
                        "candidate_created": True,
                        "candidate_status": prepared.candidate.status.value,
                    },
                    evidence=planned.planning_evidence,
                )
                return response
        except CandidateGenerationError as exc:
            candidate_error_evidence: dict[str, Any] = {}
            if "planned" in locals():
                candidate_error_evidence["planning"] = planned.planning_evidence or {}
            if getattr(exc, "evidence", None):
                candidate_error_evidence["candidate_generation"] = exc.detail()
            raise PreparationStageError(
                "CANDIDATE_PERSISTENCE",
                getattr(exc, "code", None) or "CANDIDATE_PREPARATION_FAILED",
                str(exc),
                exc,
                evidence=candidate_error_evidence,
            ) from exc
        except PreparationStageError:
            # Already classified by an inner handler (e.g. H3_PROMPT_COMPILE,
            # QUALITY_VALIDATION, REFERENCE_STAGING_FAILED) -- must not be
            # re-wrapped as a generic CANDIDATE_PERSIST_FAILED below.
            raise
        except Exception as exc:
            persistence_evidence: dict[str, Any] = {}
            if "planned" in locals():
                persistence_evidence["planning"] = planned.planning_evidence or {}
            if "references" in locals():
                persistence_evidence["resolved_reference_injections"] = [
                    item.model_dump(mode="json") for item in references
                ]
            if "preset" in locals() and preset is not None:
                try:
                    persistence_evidence["reference_preset_snapshot"] = reference_preset_snapshot(
                        session, preset
                    )
                except Exception:
                    persistence_evidence["reference_preset_snapshot"] = None
            raise PreparationStageError(
                "CANDIDATE_PERSISTENCE",
                "CANDIDATE_PERSIST_FAILED",
                f"Candidate database persistence failed: {exc}",
                exc,
                evidence=persistence_evidence,
            ) from exc

    except PreparationStageError as stage_exc:
        if runtime_acquired:
            try:
                await _switch_runtime_if_available(request, RuntimeMode.RENDER)
                runtime_acquired = False
            except Exception as cleanup_exc:
                # Preserve the true pipeline failure and expose cleanup only
                # as sanitized diagnostic metadata below.
                stage_exc.message = f"{stage_exc.message} (runtime cleanup failed: {cleanup_exc})"

        _record_preparation_stage(
            request,
            preparation_run_id,
            PreparationStage(stage_exc.stage)
            if stage_exc.stage in {item.value for item in PreparationStage}
            else PreparationStage.RESPONSE_FINALIZATION,
            event_type="PREPARATION_FAILED",
            status_value="FAILED",
            error_code=stage_exc.error_code,
            error_message=stage_exc.message,
            payload={"candidate_created": False},
            evidence=stage_exc.evidence,
        )
        # 獲取失敗後的資源狀態
        resource_state_after = "UNKNOWN"
        llm_state_after = "UNKNOWN"
        comfyui_state_after = "UNKNOWN"
        if runtime_service is not None:
            try:
                st = await runtime_service.status()
                resource_state_after = st.state
                llm_state_after = "ONLINE" if st.llm_available else "OFFLINE"
                comfyui_state_after = "ONLINE" if st.comfyui_available else "OFFLINE"
            except Exception:
                pass

        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "stage": stage_exc.stage,
                "error_code": stage_exc.error_code,
                "message": stage_exc.message,
                "retryable": stage_exc.retryable,
                "candidate_created": False,
                "candidate_id": None,
                "pipeline_run_id": str(preparation_run_id) if preparation_run_id else None,
                "resource_state_before": resource_state_before,
                "resource_state_after": resource_state_after,
                "llm_state": llm_state_after,
                "comfyui_state": comfyui_state_after,
                "planning_evidence": stage_exc.evidence,
            },
        ) from stage_exc
    finally:
        # LF2-R4T-F13: release the single-flight lease unconditionally
        # (success, HTTPException, or any other exception) so the next
        # caller for this Episode can claim fresh.
        with request.app.state.session_factory() as release_session:
            release_episode_production_lease(
                release_session, episode_id=episode_id, command_id=preparation_run_id
            )
            release_session.commit()


@router.post(
    "/episodes/{episode_id}/auto-produce-next",
    response_model=AutoProductionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def auto_produce_next_clip(
    episode_id: uuid.UUID,
    payload: AutoPrepareNextRequest,
    request: Request,
) -> AutoProductionResponse:
    """Run the backend-owned next-Clip planning/render handoff."""
    from h3_studio.production.continuous_production import auto_produce_next

    try:
        result = await auto_produce_next(
            request,
            episode_id,
            idempotency_key=payload.idempotency_key,
            creative_direction=payload.creative_direction,
            seed=payload.seed,
            trigger="AUTO",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        with request.app.state.session_factory() as session:
            run = session.scalar(
                select(PipelineRun).where(PipelineRun.idempotency_key == payload.idempotency_key)
            )
            command = session.scalar(
                select(ProductionCommand).where(
                    ProductionCommand.idempotency_key == payload.idempotency_key
                )
            )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "stage": run.stage if run is not None else "AUTO_NEXT",
                "error_code": run.error_code if run is not None else "AUTO_NEXT_FAILED",
                "message": run.error_message if run is not None else str(exc)[:500],
                "pipeline_run_id": str(run.id) if run is not None else None,
                "candidate_id": str(run.candidate_id) if run and run.candidate_id else None,
                "command_id": str(command.id) if command is not None else None,
                "retryable": bool(command and command.retryable),
                "failure_evidence": (
                    dict(command.failure_evidence_json or {}) if command is not None else {}
                ),
            },
        ) from exc
    return AutoProductionResponse(
        run_id=result.run_id,
        candidate_id=result.candidate_id,
        render_submitted=result.render_submitted,
        status=result.status,
    )


@router.post(
    "/episodes/{episode_id}/generate-next",
    response_model=AutoProductionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_next_clip(
    episode_id: uuid.UUID,
    payload: AutoPrepareNextRequest,
    request: Request,
) -> AutoProductionResponse:
    """Start the normal manual production command.

    Manual generation deliberately shares the continuous orchestrator with
    approve/reject auto-advance.  The route is only an operator trigger; it
    does not select a clip, candidate, workflow, or continuation source.
    """
    from h3_studio.production.continuous_production import auto_produce_next

    try:
        result = await auto_produce_next(
            request,
            episode_id,
            idempotency_key=payload.idempotency_key,
            creative_direction=payload.creative_direction,
            seed=payload.seed,
            trigger="MANUAL",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        with request.app.state.session_factory() as session:
            run = session.scalar(
                select(PipelineRun).where(PipelineRun.idempotency_key == payload.idempotency_key)
            )
            command = session.scalar(
                select(ProductionCommand).where(
                    ProductionCommand.idempotency_key == payload.idempotency_key
                )
            )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "stage": run.stage if run is not None else "AUTO_NEXT",
                "error_code": run.error_code if run is not None else "MANUAL_PRODUCTION_FAILED",
                "message": run.error_message if run is not None else str(exc)[:500],
                "pipeline_run_id": str(run.id) if run is not None else None,
                "candidate_id": str(run.candidate_id) if run and run.candidate_id else None,
                "command_id": str(command.id) if command is not None else None,
                "retryable": bool(command and command.retryable),
                "failure_evidence": (
                    dict(command.failure_evidence_json or {}) if command is not None else {}
                ),
            },
        ) from exc
    return AutoProductionResponse(
        run_id=result.run_id,
        candidate_id=result.candidate_id,
        render_submitted=result.render_submitted,
        status=result.status,
    )


@router.post(
    "/episodes/{episode_id}/retry-production",
    response_model=AutoProductionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_production(
    episode_id: uuid.UUID,
    payload: RetryProductionRequest,
    request: Request,
) -> AutoProductionResponse:
    """Retry a failed Phase-B production handoff without repeating its decision."""
    retry_action: RetryAction | None = None
    parent_candidate_id: uuid.UUID | None = None
    with request.app.state.session_factory() as session:
        run = session.get(PipelineRun, payload.run_id) if payload.run_id else None
        command = session.get(ProductionCommand, payload.command_id) if payload.command_id else None
        if run is not None and run.episode_id != episode_id:
            raise HTTPException(status_code=404, detail="production run does not belong to episode")
        if command is not None and command.episode_id != episode_id:
            raise HTTPException(status_code=404, detail="production command does not belong to episode")
        if run is None and command is not None and command.pipeline_run_id:
            run = session.get(PipelineRun, command.pipeline_run_id)
        if run is None and command is None:
            raise HTTPException(status_code=404, detail="production retry target does not exist")
        if run is not None and run.status != "FAILED":
            raise HTTPException(status_code=409, detail="only a failed production run can be retried")
        if command is not None and command.status not in {
            "FAILED",
            "FAILED_RETRYABLE",
            "PHASE_B_FAILED",
        }:
            raise HTTPException(status_code=409, detail="only a failed production command can be retried")
        if run is not None:
            idempotency_key = run.idempotency_key
        else:
            assert command is not None
            idempotency_key = command.idempotency_key
        if command is not None:
            snapshot = command.target_snapshot_json or {}
            raw_action = snapshot.get("retry_action")
            if raw_action:
                try:
                    retry_action = RetryAction(str(raw_action))
                except ValueError:
                    retry_action = None
            raw_source = snapshot.get("source_candidate_id")
            if raw_source and command.command_type == "REGENERATE_AFTER_REJECTION":
                try:
                    parent_candidate_id = uuid.UUID(str(raw_source))
                except ValueError:
                    parent_candidate_id = None

    from h3_studio.production.continuous_production import auto_produce_next

    try:
        result = await auto_produce_next(
            request,
            episode_id,
            idempotency_key=idempotency_key,
            trigger="RETRY",
            parent_candidate_id=parent_candidate_id,
            retry_action=retry_action,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        with request.app.state.session_factory() as session:
            command = session.scalar(
                select(ProductionCommand).where(
                    ProductionCommand.idempotency_key == idempotency_key
                )
            )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "stage": command.current_stage if command is not None else "RETRY",
                "error_code": command.error_code if command is not None else "PRODUCTION_RETRY_FAILED",
                "message": command.error_message if command is not None else str(exc)[:500],
                "command_id": str(command.id) if command is not None else None,
                "retryable": bool(command and command.retryable),
                "failure_evidence": (
                    dict(command.failure_evidence_json or {}) if command is not None else {}
                ),
            },
        ) from exc
    return AutoProductionResponse(
        run_id=result.run_id,
        candidate_id=result.candidate_id,
        render_submitted=result.render_submitted,
        status=result.status,
    )


@router.post("/preview", response_model=PromptPreviewResponse)
async def preview_prompt(spec: ClipSpec) -> PromptPreviewResponse:
    master = PromptMaster()
    return PromptPreviewResponse(
        prompt_master_version=master.version,
        prompt=master.format(spec),
    )


@router.post("/review-clip-spec", response_model=ClipCritique)
async def review_clip_spec(spec: ClipSpec, request: Request) -> ClipCritique:
    """Run deterministic gate plus one bounded data-only LLM critique."""
    from h3_studio.planning.quality_gate import validate_clip_quality

    report = validate_clip_quality(spec)
    try:
        async with _active_llm_provider(request, max_retries=1) as provider:
            payload = await PlanningService(provider).propose_structured(
                ClipCritique,
                {
                    "clip_spec": spec.model_dump(mode="json"),
                    "deterministic_gate": {
                        "hard_errors": list(report.hard_errors),
                        "warnings": list(report.warnings),
                        "risk_scores": report.risk_scores,
                    },
                },
                instruction=CLIP_CRITIC_SYSTEM_PROMPT,
            )
    except PlanningServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return ClipCritique.model_validate(payload)


@router.post("/repair-clip-spec", response_model=ClipSpecRepairResponse)
async def repair_clip_spec(
    payload: ClipSpecRepairRequest,
    request: Request,
) -> ClipSpecRepairResponse:
    """Apply one bounded LLM repair, then deterministically preview it."""
    from h3_studio.story.speech_authority import SpeechRequirement

    try:
        resolved_speech_requirement = (
            SpeechRequirement(payload.speech_requirement)
            if payload.speech_requirement is not None
            else SpeechRequirement.OPTIONAL
        )
    except (TypeError, ValueError):
        resolved_speech_requirement = SpeechRequirement.OPTIONAL
    try:
        async with _active_llm_provider(request, max_retries=0) as provider:
            repaired = await PlanningService(provider).repair_clip_spec(
                payload.spec,
                payload.critique.model_dump(mode="json"),
                human_feedback=payload.human_feedback,
                speech_requirement=resolved_speech_requirement,
            )
    except PlanningServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    master = PromptMaster()
    return ClipSpecRepairResponse(
        clip_spec=repaired,
        prompt_master_version=master.version,
        prompt=master.format(repaired),
    )


@router.post("/plan", response_model=ClipPlanResponse)
async def plan_clip(request: Request, packet: StoryPacket) -> ClipPlanResponse:
    return await _plan_packet(request, packet)


@router.post("/episodes/{episode_id}/plan-next", response_model=ClipPlanResponse)
async def plan_next_clip(
    episode_id: uuid.UUID,
    request: Request,
    packet: StoryPacket,
) -> ClipPlanResponse:
    """Plan from canonical Episode state, never from an arbitrary latest candidate."""

    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        try:
            point = resolve_episode_resume_point(session, episode_id)
        except EpisodeResumeError as exc:
            detail = str(exc)
            code = (
                status.HTTP_404_NOT_FOUND
                if detail == "episode does not exist"
                else status.HTTP_409_CONFLICT
            )
            raise HTTPException(status_code=code, detail=detail) from exc

    updates: dict[str, object] = {}
    if point.actual_ending_state:
        updates["entry_state"] = point.actual_ending_state
        updates["previous_actual_ending_state"] = {
            **point.actual_ending_state,
            "source_clip_id": str(point.last_canonical_clip_id)
            if point.last_canonical_clip_id
            else None,
            "source_candidate_id": str(point.last_canonical_candidate_id)
            if point.last_canonical_candidate_id
            else None,
        }
        updates["canonical_history"] = (
            *packet.canonical_history,
            {
                "clip_id": str(point.last_canonical_clip_id),
                "candidate_id": str(point.last_canonical_candidate_id),
                "actual_ending_state": point.actual_ending_state,
            },
        )
    return await _plan_packet(request, packet.model_copy(update=updates))


async def _plan_packet(request: Request, packet: StoryPacket) -> ClipPlanResponse:
    try:
        async with _active_llm_provider(request) as provider:
            service = PlanningService(
                provider,
                two_stage_dialogue_planning_enabled=getattr(
                    request.app.state.settings, "two_stage_dialogue_planning_enabled", True
                ),
            )
            spec = await service.plan_active(packet)
            quality_report = getattr(spec, "_quality_report", None)
            repair_history = getattr(spec, "_repair_history", None)
    except PlanningServiceError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    master = PromptMaster()
    return ClipPlanResponse(
        clip_spec=spec,
        prompt_master_version=master.version,
        prompt=master.format(spec),
        quality_report=quality_report,
        repair_history=repair_history,
        dialogue_continuation_plan=getattr(spec, "_dialogue_split_plan", None),
        dialogue_arc_plan=getattr(spec, "_dialogue_arc_plan", None),
    )


@router.get("/llm/health")
async def llm_health(request: Request) -> LLMHealth:
    try:
        async with _active_llm_provider(request) as provider:
            return await provider.health()
    except LLMProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="llama.cpp provider is unavailable or returned an invalid response",
        ) from exc


@router.get("/llm/capabilities", response_model=LLMCapabilities)
async def llm_capabilities(request: Request) -> LLMCapabilities:
    try:
        async with _active_llm_provider(request) as provider:
            return await provider.capabilities()
    except LLMProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="llama.cpp capabilities are unavailable",
        ) from exc


@router.post(
    "/prepare-candidate",
    response_model=CandidatePreparationResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def prepare_planned_candidate(
    payload: CandidatePreparationRequest,
    request: Request,
) -> CandidatePreparationResponse:
    factory: sessionmaker[Session] = request.app.state.session_factory
    try:
        with factory() as session:
            clip = session.get(Clip, payload.clip_id)
            if clip is None:
                raise CandidateGenerationError("clip does not exist")
            if link_planned(session, clip.id):
                session.commit()
                clip = session.get(Clip, payload.clip_id)
            from h3_studio.api.routes.pipeline import clip_preflight

            preflight_res = await clip_preflight(clip.id, request)
            if not preflight_res.get("planning_ready", preflight_res["ready"]):
                blocked = [
                    c["label"]
                    for c in preflight_res["checks"]
                    if c["status"] in ("BLOCKED", "ERROR")
                ]
                raise CandidateGenerationError(
                    f"Candidate preparation is blocked by preflight checks: {', '.join(blocked)}"
                )
            # Parity with auto_plan_next_clip: resolve the same real
            # StoryPacket from the Clip's current Act/Scene/Beat position so
            # evaluate_production_contract's scope/story/temporal/ending
            # checks (which are unconditionally driven by `packet`, never by
            # the Clip's own DB columns directly) can resolve. Without this,
            # `packet` stays None and those checks block every Candidate
            # prepared through this route regardless of reference staging --
            # a second, closely-related gap found while regression-testing
            # the staging fix (see docs/PR5B_PREFLIGHT_APP_ACCEPTANCE.md).
            story_packet_context = build_story_packet_context(
                clip.episode,
                runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
            )
            try:
                story_packet = StoryPacket.model_validate(story_packet_context)
            except Exception as exc:
                raise CandidateGenerationError(f"STORY_POSITION_UNRESOLVED: {exc}") from exc

            story_packet = apply_v3_scene_packet_authority(
                session, clip, payload.spec.model_dump(mode="json"), story_packet
            )
            transition_mode = story_packet.scene_transition_authority
            segment = turn_plan(session, clip.id) if uses_v31(session, clip.id) else None
            segment_role, segment_context = join_plan(session, segment)
            segment_role, segment_context, story_packet = resolve_same_scene_continuity(
                session,
                clip,
                payload.spec.model_dump(mode="json"),
                story_packet,
                segment_role,
                segment_context,
            )
            if segment_role == "START":
                transition_mode = SceneTransitionMode.NEW_SCENE_REESTABLISH
                # a cut to a new scene re-establishes the shot; the packet must carry the same authority
                story_packet = story_packet.model_copy(update={"scene_transition_authority": transition_mode})
            elif segment_role is not None:
                transition_mode = SceneTransitionMode.SAME_SCENE_CONTINUATION

            profiles = ensure_builtin_workflow_profiles(session, clip.episode.project)
            selection = resolve_candidate_workflow(
                clip.episode.project,
                clip.episode,
                clip_index=clip.clip_index,
                profiles=profiles,
                session=session,
                scene_transition_mode=transition_mode,
                retry_action=RetryAction.SPEAKER_FIX_5CTX if segment_role == "SPEAKER_FIX" else None,
            )

            expected_mode = (
                WorkflowMode.START
                if clip.clip_index == 1
                or transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH
                else WorkflowMode.CONTINUE
            )

            if payload.workflow_profile_id is not None:
                requested_profile = session.get(WorkflowProfile, payload.workflow_profile_id)
                if (
                    requested_profile is None
                    or requested_profile.project_id != clip.episode.project_id
                    or not requested_profile.is_active
                ):
                    raise WorkflowSelectionError(
                        f"workflow profile does not exist: {payload.workflow_profile_id}"
                    )
                if requested_profile.mode is not expected_mode:
                    raise CandidateGenerationError(
                        f"clip {clip.clip_index} requires {expected_mode.value} workflow"
                    )
                profile = requested_profile
                workflow_role = (
                    WorkflowRole.START
                    if requested_profile.mode is WorkflowMode.START
                    else (
                        selection.role
                        if selection.role in (WorkflowRole.CONTINUE, WorkflowRole.SPEAKER_FIX)
                        else WorkflowRole.CONTINUE
                    )
                )
            else:
                profile = selection.profile
                workflow_role = selection.role

            empty_plate_match = (
                resolve_empty_plate_route(
                    session,
                    clip,
                    payload.spec.model_dump(mode="json"),
                    settings=request.app.state.settings,
                )
                if uses_v31(session, clip.id)
                else None
            )
            preset = None
            refs_expanded = False
            reference_preset_id = payload.reference_preset_id
            if empty_plate_match is not None:
                plate_profile, plate_ref = empty_plate_match
                profile = plate_profile
                workflow_role = WorkflowRole.START
                transition_mode = SceneTransitionMode.NEW_SCENE_REESTABLISH
                story_packet = story_packet.model_copy(update={"scene_transition_authority": transition_mode})
                segment_role = "START"
                segment_context = None
                reference_preset_id = None
                references = (_empty_plate_injection(plate_ref),)
            else:
                if reference_preset_id is not None:
                    preset = session.get(ReferencePreset, reference_preset_id)
                    if preset is None or preset.project_id != clip.episode.project_id:
                        raise ReferenceAuthorityError("reference preset does not belong to project")
                elif payload.reference_ids is None and not payload.references:
                    preset = resolve_effective_reference_preset(
                        session, clip.episode.project_id, episode=clip.episode
                    )
                    reference_preset_id = preset.id
                if preset is not None:
                    references = reference_preset_injections(session, preset)
                    if payload.reference_preset_id is None and uses_v31(session, clip.id):
                        references, refs_expanded = expand_v3_references(
                            session, clip.episode.project_id, references
                        )
                elif payload.reference_ids is not None:
                    references = resolve_locked_references(
                        session,
                        project_id=clip.episode.project_id,
                        workflow_profile_id=profile.id,
                        reference_ids=payload.reference_ids,
                    )
                else:
                    references = payload.references

            # Parity with auto_plan_next_clip (a third, closely-related gap
            # found while regression-testing the staging fix): the
            # production contract's EXECUTION_COMPILER check unconditionally
            # requires proposal_sha256/compiled_authority_hash, which only
            # execution_contract.compile_llm_proposal stamps. A raw,
            # caller-supplied ClipSpec (never compiled) blocks every
            # Candidate -- dialogue or NO_DIALOGUE -- with
            # EXECUTABLE_CLIPSPEC_UNRESOLVED regardless of reference staging
            # or story position. Route the exact same ClipSpec content
            # through the real compiler, supplying the caller's own
            # bindings as authority_bindings (the compiler otherwise
            # resolves bindings from live LLM-planning authority, which does
            # not exist for a hand-composed ClipSpec).
            llm_proposal = LLMClipProposal(
                purpose=payload.spec.purpose,
                story_intent=payload.spec.story_intent,
                style=payload.spec.style,
                continuity=payload.spec.continuity,
                camera=payload.spec.camera,
                actions=payload.spec.actions,
                audio=payload.spec.audio,
                music_intent=payload.spec.music_intent,
                ending_state=payload.spec.ending_state,
                planned_ending_state=payload.spec.planned_ending_state,
                dialogue_turns=tuple(
                    LLMDialogueTurn(**turn.model_dump()) for turn in payload.spec.dialogue_turns
                ),
                intentional_vocal_events=payload.spec.intentional_vocal_events,
                clip_mode=payload.spec.clip_mode,
                silent_tail_seconds=payload.spec.silent_tail_seconds,
                silent_head_seconds=payload.spec.silent_head_seconds,
                beat_events_advanced=payload.spec.beat_events_advanced,
                emotional_goal=payload.spec.emotional_goal,
                relationship_change=payload.spec.relationship_change,
                information_change=payload.spec.information_change,
                subtext=payload.spec.subtext,
                present_subject_keys=payload.spec.present_subject_keys,
                scene_director_plan=payload.spec.scene_director_plan,
                shot_intent=payload.spec.shot_intent,
                spatial_blocking=payload.spec.spatial_blocking,
                dialogue_mode="NO_DIALOGUE" if payload.spec.is_silent else "ORDINARY_DIALOGUE",
            )
            try:
                executable_spec = compile_llm_proposal(
                    llm_proposal, story_packet, authority_bindings=payload.spec.bindings,
                )
                v31_fields = {k: getattr(payload.spec, k) for k in ("scene_id", "blocking", "shot_plan", "continuation_next_same_speaker") if getattr(payload.spec, k)}
                if v31_fields:
                    executable_spec = executable_spec.model_copy(update=v31_fields)
            except ValueError as exc:
                raise CandidateGenerationError(f"EXECUTABLE_CLIPSPEC_UNRESOLVED: {exc}") from exc

            with compiler_owns_timing(uses_v31(session, payload.clip_id)):
                generation_request = await build_candidate_generation_request(
                    clip_id=payload.clip_id,
                    workflow_profile_id=profile.id,
                    spec=executable_spec,
                    seed=payload.seed,
                    output_prefix=payload.output_prefix,
                    latent_prefix=payload.latent_prefix,
                    references=references,
                    video_context=payload.video_context or segment_context,
                    audio_context=payload.audio_context,
                    ref_image_size=payload.ref_image_size,
                    workflow_set_key=selection.workflow_set.key,
                    workflow_role=workflow_role,
                    reference_preset_id=reference_preset_id,
                    manual_override_json=payload.manual_override_json,
                    production_command_key=None,
                    dialogue_continuation_plan=payload.dialogue_continuation_plan,
                    dialogue_arc_plan=payload.dialogue_arc_plan,
                    packet=story_packet,
                    **({"scene_transition_mode": transition_mode} if segment_role == "START" else {}),
                )

            # Parity with auto_plan_next_clip: stage the exact resolved
            # references into ComfyUI's input root before candidate
            # generation, and carry the resulting checksum evidence into the
            # request. Without this, every reference_snapshot entry's
            # "staging" stays null and REFERENCE_VOICE_ROLES (a REQUIRED
            # obligation) is permanently unsatisfiable for any dialogue
            # Candidate prepared through this route (see
            # docs/PR5B_PREFLIGHT_APP_ACCEPTANCE.md, Finding 2).
            generation_request = maybe_apply_v31(session, generation_request)
            if segment_role == "SPEAKER_FIX":  # the 22/5 workflow is only accepted with this typed reason
                generation_request = replace(generation_request, retry_action=RetryAction.SPEAKER_FIX_5CTX)
            promote_planned(session, generation_request.clip_id)
            try:
                staged = stage_reference_injections(
                    session,
                    generation_request.references,
                    project_root=request.app.state.settings.resolved_project_root,
                    input_root=request.app.state.settings.comfyui_input_root,
                )
            except ReferenceStagingError as exc:
                raise CandidateGenerationError(f"Reference staging failed: {exc}") from exc
            generation_request = replace(
                generation_request,
                references=staged.references,
                reference_staging_json={
                    "required": len(staged.records),
                    "staged": len(staged.records),
                    "ready": staged.ready,
                    "references": list(staged.records),
                },
            )

            if empty_plate_match is None:
                if refs_expanded:
                    validate_v3_registry_speaker_graph(
                        session,
                        project_id=clip.episode.project_id,
                        spec=payload.spec,
                        references=references,
                    )
                elif preset is not None:
                    validate_clip_spec_speaker_authority(session, preset, payload.spec)
                else:
                    validate_locked_speaker_graph(
                        session,
                        project_id=clip.episode.project_id,
                        workflow_profile_id=profile.id,
                        spec=payload.spec,
                        references=references,
                    )
            # Parity with auto_plan_next_clip: supply the real ComfyUI node
            # metadata and configured input root so offline_injector_validation
            # is genuinely evaluated (not left absent), matching the render
            # preflight's real, unweakened requirement (see
            # docs/PR5B_PREFLIGHT_APP_ACCEPTANCE.md, PR-5B rerun finding).
            # Without this, every Candidate prepared through this route was
            # permanently blocked at submission by OFFLINE_INJECTOR_REQUIRED.
            prepared = prepare_candidate_generation(
                session,
                _workflow_injector(request),
                generation_request,
                object_info=await _comfyui_object_info(request),
                input_root=request.app.state.settings.comfyui_input_root,
            )
            return CandidatePreparationResponse(
                candidate_id=prepared.candidate.id,
                render_job_id=prepared.render_job.id,
                clip_id=prepared.candidate.clip_id,
                candidate_number=prepared.candidate.candidate_number,
                candidate_status=prepared.candidate.status.value,
                render_job_status=prepared.render_job.status.value,
                prompt_master_version=(
                    prepared.candidate.prompt_master_version or PromptMaster.version
                ),
            )
    except (SpeakerBindingError, WorkflowSelectionError, V31Error) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except ClipQualityGateError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except (ReferenceResolutionError, ReferenceAuthorityError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except CandidateGenerationError as exc:
        detail: str | dict[str, Any] = exc.detail() if exc.code else str(exc)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail) from exc
    except (WorkflowInjectionError, WorkflowLoadError, WorkflowManifestError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="candidate workflow preparation failed",
        ) from exc


@router.post(
    "/candidates/{candidate_id}/submit",
    response_model=CandidateSubmissionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def submit_planned_candidate(
    candidate_id: uuid.UUID,
    request: Request,
) -> CandidateSubmissionResponse:
    """Authorize one prepared Candidate for the render worker.

    This endpoint intentionally does not call ComfyUI.  The durable QUEUED
    state is the handoff to the worker, which is the only submission boundary.
    """

    factory: sessionmaker[Session] = request.app.state.session_factory
    settings = request.app.state.settings
    with factory() as session:
        try:
            candidate = session.get(Candidate, candidate_id)
            if candidate is None:
                raise CandidateGenerationError("candidate does not exist")
            runtime_payload: dict[str, Any] = {}
            runtime_service = getattr(request.app.state, "runtime_service", None)
            if runtime_service is not None:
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
            # PREPARED is the new safe state and must pass the single render
            # gate.  QUEUED is retained only for legacy already-authorized
            # jobs so existing recovery/submission records remain operable.
            render_preflight = None
            if candidate.status is CandidateStatus.PREPARED:
                render_context = build_production_context(
                    session,
                    candidate.clip.episode_id,
                    runtime=runtime_payload,
                    application_settings=settings,
                )
                render_preflight = render_context.get("render_preflight")
            if candidate.status is CandidateStatus.PREPARED and (
                not isinstance(render_preflight, dict) or not render_preflight.get("ready")
            ):
                blockers = (
                    render_preflight.get("blockers", [])
                    if isinstance(render_preflight, dict)
                    else []
                )
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "RENDER_PREFLIGHT_BLOCKED",
                        "message": "Candidate cannot be rendered until Render Preflight passes.",
                        "blockers": blockers,
                    },
                )
            authorization_added = candidate.status is CandidateStatus.PREPARED
            if candidate.status is CandidateStatus.PREPARED:
                queue_prepared_candidate_generation(session, candidate_id)
            try:
                await _switch_runtime_if_available(request, RuntimeMode.RENDER)
            except Exception as exc:
                if authorization_added:
                    revoke_render_authorization(session, candidate_id)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"runtime could not switch to render mode: {exc}",
                ) from exc
            prepared = restore_prepared_candidate_generation(session, candidate_id)
        except CandidateGenerationError as exc:
            detail = str(exc)
            code = (
                status.HTTP_404_NOT_FOUND
                if detail == "candidate does not exist"
                else status.HTTP_409_CONFLICT
            )
            raise HTTPException(status_code=code, detail=detail) from exc
        return CandidateSubmissionResponse(
            candidate_id=prepared.candidate.id,
            render_job_id=prepared.render_job.id,
            candidate_status=prepared.candidate.status.value,
            render_job_status=prepared.render_job.status.value,
            external_job_id=prepared.render_job.external_job_id,
        )


@router.get("/episodes/{episode_id}/pre-plan-context", response_model=PrePlanContextResponse)
def get_pre_plan_context(episode_id: uuid.UUID, request: Request) -> PrePlanContextResponse:
    with request.app.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")

        runtime_first_enabled = request.app.state.settings.runtime_first_pacing_enabled
        progress = resolve_story_progress(episode, runtime_first_enabled=runtime_first_enabled)
        packet_ctx = build_story_packet_context(episode, runtime_first_enabled=runtime_first_enabled)

        director_ctx = packet_ctx.get("creative_director_context") or {}
        presence = {
            "character": bool(director_ctx.get("characters")),
            "world": bool(director_ctx.get("world")),
            "relationship": bool(director_ctx.get("relationships")),
            "directing": bool(director_ctx.get("directing")),
            "audio": bool(director_ctx.get("audio")),
        }

        profiles = ensure_builtin_workflow_profiles(session, episode.project)
        try:
            selection = resolve_candidate_workflow(
                episode.project,
                episode,
                clip_index=progress.accepted_clip_count + 1,
                profiles=profiles,
                session=session,
            )
            role = selection.role.value
            profile_key = selection.profile.key
        except Exception:
            role = None
            profile_key = None

        try:
            preset, _preset_source = resolve_reference_preset_source(
                session, episode.project_id, episode=episode
            )
            preset_name = f"{preset.display_name} (v{preset.version})" if preset else None
            preset_evidence = reference_preset_snapshot(session, preset) if preset else {}
            grouped_bindings: dict[str, dict[str, Any]] = {}
            for member in preset_evidence.get("members", []):
                identity = member.get("subject_key") or member.get("entity_key")
                if not identity:
                    continue
                binding = grouped_bindings.setdefault(
                    str(identity),
                    {
                        "entity": member.get("entity_key"),
                        "subject": member.get("subject_key"),
                        "speaker": member.get("speaker_key"),
                        "primary_voice": False,
                        "picture_slots": [],
                        "audio_slot": None,
                        "voice_reference": None,
                        "locked": True,
                    },
                )
                if member.get("slot_kind") == "PICTURE":
                    binding["picture_slots"].append(member.get("slot_index"))
                if member.get("slot_kind") == "AUDIO":
                    binding["audio_slot"] = member.get("slot_index")
                    binding["voice_reference"] = member.get("reference_key")
                    binding["primary_voice"] = member.get("is_primary_voice", False)
                binding["locked"] = binding["locked"] and member.get("is_locked", False)
            authoritative_bindings = list(grouped_bindings.values())
        except Exception:
            preset_name = None
            authoritative_bindings = []

        precedence = [
            "1. Approved actual Story Memory & Ending State (最高連續性權威)",
            "2. Current active Beat targets / objectives",
            "3. Episode Bible / Creative Director Context",
            "4. Project default presets & settings (過時計畫備份, 衝突時被覆蓋)",
        ]

        act_title = packet_ctx.get("act_title")
        scene_title = packet_ctx.get("scene_title")
        beat_title = packet_ctx.get("beat_title")

        return PrePlanContextResponse(
            project_name=episode.project.name,
            episode_title=episode.title,
            current_act=act_title,
            current_scene=scene_title,
            current_beat=beat_title,
            remaining_clip_budget=progress.remaining_clip_budget,
            creative_director_context_presence=presence,
            active_preset_name=preset_name,
            resolved_workflow_role=role,
            resolved_workflow_profile=profile_key,
            current_canonical_ending=packet_ctx.get("entry_state"),
            precedence_description=precedence,
            authoritative_bindings=authoritative_bindings,
            planner_input_snapshot_hash=hashlib.sha256(
                json.dumps(packet_ctx, sort_keys=True, separators=(",", ":"), default=str).encode()
            ).hexdigest(),
            pacing={
                "beat_execution_plan": packet_ctx.get("beat_execution_plan", {}),
                "clip_planning_envelope": packet_ctx.get("clip_planning_envelope", {}),
                "episode_target_runtime_sec": packet_ctx.get("pacing", {}).get(
                    "episode_target_runtime_sec", episode.target_runtime_sec
                ),
            },
        )


@router.get(
    "/candidates/{candidate_id}/inspector-metadata", response_model=CandidateInspectorMetadata
)
async def get_candidate_inspector_metadata(
    candidate_id: uuid.UUID, request: Request
) -> CandidateInspectorMetadata:
    from h3_studio.planning.quality_gate import validate_clip_quality
    from h3_studio.production.reference_authority import resolve_speaker

    with request.app.state.session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")

        clip = candidate.clip
        episode = clip.episode
        project = episode.project

        # 1. StoryPacket
        story_packet_dict = candidate.qc_review_json.get("story_packet")
        if not story_packet_dict:
            try:
                story_packet_dict = build_story_packet_context(
                    episode,
                    runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
                )
            except Exception:
                story_packet_dict = {}

        # 2. ClipSpec
        clip_spec_dict = dict(candidate.clip_spec_json)
        try:
            # A persisted Candidate's clip_spec_json is always an
            # ExecutableClipSpec dump (compile_llm_proposal always attaches
            # proposal_sha256/compiled_authority_hash/field_provenance) --
            # the strict base ClipSpec (extra="forbid") rejects those fields
            # outright. Validate against the actual persisted shape so the
            # inspector can surface field_provenance/compiler evidence.
            spec_obj = ExecutableClipSpec.model_validate(clip_spec_dict)
        except Exception as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Candidate has invalid ClipSpec: {exc}",
            ) from exc

        # 3. Quality Gate
        stages_data = candidate.qc_review_json.get("stages")
        if not stages_data or "stages" not in candidate.qc_review_json:
            try:
                from h3_studio.planning.schemas import StoryPacket as StoryPacketSchema

                packet_obj = (
                    StoryPacketSchema.model_validate(story_packet_dict)
                    if story_packet_dict
                    else None
                )
                report = validate_clip_quality(spec_obj, packet_obj)

                serialized_stages = {}
                for stage_name, stage in report.stages.items():
                    serialized_stages[stage_name] = {
                        "status": stage.status,
                        "issues": list(stage.issues),
                    }

                quality_report = {
                    "passed": report.passed,
                    "stages": serialized_stages,
                    "warnings": list(report.warnings),
                    "risk_scores": dict(report.risk_scores),
                }
            except Exception:
                quality_report = {
                    "passed": False,
                    "stages": {},
                    "warnings": ["Persisted ClipSpec could not be revalidated."],
                    "risk_scores": {},
                }
        else:
            quality_report = dict(candidate.qc_review_json)

        runtime_service = getattr(request.app.state, "runtime_service", None)
        runtime: dict[str, Any] = {}
        if runtime_service is not None:
            try:
                runtime_status = await runtime_service.status()
                runtime = (
                    runtime_status.model_dump(mode="json")
                    if hasattr(runtime_status, "model_dump")
                    else dict(runtime_status)
                )
            except Exception:
                runtime = {"comfyui_available": False}
        render_preflight = build_candidate_render_preflight(
            candidate,
            application_settings=request.app.state.settings,
            runtime=runtime,
            active_render_jobs=int(
                session.scalar(
                    select(func.count(RenderJob.id)).where(
                        RenderJob.status.in_(
                            [
                                RenderJobStatus.QUEUED,
                                RenderJobStatus.SUBMITTED,
                                RenderJobStatus.RUNNING,
                            ]
                        )
                    )
                )
                or 0
            ),
        )
        ready_to_render = bool(render_preflight["ready"])

        # 4. Repair History
        repair_history = candidate.qc_review_json.get("repair_history") or []

        # 5. Story Position
        story_position = {
            "project_name": project.name,
            "episode_title": episode.title,
            "act_title": story_packet_dict.get("act_title", "N/A"),
            "scene_title": story_packet_dict.get("scene_title", "N/A"),
            "beat_title": story_packet_dict.get("beat_title", "N/A"),
            "clip_index": clip.clip_index,
        }

        bible = dict(episode.bible_json or {})
        meta = candidate.workflow_snapshot_json.get("metadata") or {}
        previous_approved_ending = (
            story_packet_dict.get("previous_actual_ending_state", {})
            if meta.get("workflow_role") != "START"
            else {}
        )
        story_authorities = {
            "episode_premise": bible.get("premise", "N/A"),
            "episode_theme": bible.get("theme", "N/A"),
            "target_runtime": bible.get("target_runtime", "N/A"),
            "current_story_memory": story_packet_dict.get("story_memory", {}),
            "previous_approved_ending_state": previous_approved_ending,
        }

        # 6. CD Context
        creative_director_context = story_packet_dict.get("creative_director_context") or {}

        # 7. Workflow metadata
        role = meta.get("workflow_role")
        profile_key = meta.get("workflow_profile_key")

        # 8. Speaker Identity
        speaker_resolutions = []
        preset_snapshot = meta.get("reference_preset_snapshot")
        active_preset = None
        if preset_snapshot and "id" in preset_snapshot:
            try:
                active_preset = session.get(ReferencePreset, uuid.UUID(preset_snapshot["id"]))
            except Exception:
                active_preset = None
        if not active_preset:
            try:
                active_preset = resolve_effective_reference_preset(session, project.id)
            except Exception:
                active_preset = None

        for binding in spec_obj.bindings:
            voice_ref = "N/A"
            audio_slot = "N/A"
            picture_refs = []
            lock_status = "UNLOCKED"

            if active_preset:
                try:
                    res = resolve_speaker(session, active_preset, binding.speaker_key)
                    voice_ref = str(res.voice_reference_id)
                    audio_slot = str(res.audio_slot)
                    picture_refs = [str(r_id) for r_id in res.identity_reference_ids]
                    lock_status = "LOCKED"
                except Exception:
                    pass

            is_active_speaker = any(
                turn.speaker_key == binding.speaker_key for turn in spec_obj.dialogue_turns
            )
            mouth_authority = (
                "Articulate (Active Speaker)" if is_active_speaker else "Silent (Lips Closed)"
            )

            speaker_resolutions.append(
                {
                    "entity": binding.character_label,
                    "subject_tag": binding.subject_tag,
                    "speaker_key": binding.speaker_key,
                    "voice_ref": voice_ref,
                    "picture_refs": picture_refs,
                    "h3_slot": audio_slot,
                    "mouth_authority": mouth_authority,
                    "lock_status": lock_status,
                }
            )

        # 9. Reference Slots
        reference_slots = []
        ref_snapshot = meta.get("reference_snapshot") or []
        for ref_item in ref_snapshot:
            reference_slots.append(
                {
                    "slot_kind": ref_item.get("slot_kind"),
                    "slot_index": ref_item.get("slot_index"),
                    "character": ref_item.get("character_label"),
                    "role": ref_item.get("role", "N/A"),
                    "version": ref_item.get("version", 1),
                    "locked": ref_item.get("is_locked", True),
                    "path": ref_item.get("managed_path") or ref_item.get("source_uri"),
                }
            )

        # 10. Continuity
        if role == "START":
            load_policy = "N/A"
            video_ctx_str = "N/A"
            audio_ctx_str = "N/A"
        else:
            load_policy = "Previous APPROVED Canonical Clip"
            video_ctx_str = str(candidate.video_context or "N/A")
            audio_ctx_str = str(candidate.audio_context or "N/A")

        workflow_continuity = {
            "workflow_role": role or "N/A",
            "workflow_profile": profile_key or "N/A",
            "workflow_set_key": meta.get("workflow_set_key", "N/A"),
            "video_context": video_ctx_str,
            "audio_context": audio_ctx_str,
            "load_authority": load_policy,
            "save_target": f"Current Clip {clip.clip_index} Candidate Target",
            "previous_canonical_id": str(clip.previous_canonical_clip_id)
            if clip.previous_canonical_clip_id
            else "None",
        }

        # 11. PromptMaster Blocks
        prompt_blocks_data = meta.get("prompt_blocks")
        if not prompt_blocks_data:
            try:
                pm_res = PromptMaster().format_to_result(
                    spec_obj,
                    speaker_audio_tags=meta.get("speaker_audio_tags"),
                    environment_authority=filter_environment_authority(
                        story_packet_dict.get("previous_actual_ending_state")
                    ),
                    # current_temporal_state has a different shape than
                    # previous_actual_ending_state -- do not apply the
                    # ending-state whitelist here.
                    current_temporal_authority=(
                        meta.get("temporal_contract", {}).get("current_temporal_state")
                        if isinstance(meta.get("temporal_contract"), dict)
                        else None
                    ),
                )
                prompt_blocks_data = [b.model_dump(mode="json") for b in pm_res.blocks]
            except Exception:
                prompt_blocks_data = []

        # 12. Final Prompt & SHA256
        final_prompt = candidate.final_prompt or ""
        prompt_sha256 = meta.get("prompt_sha256")
        if not prompt_sha256:
            prompt_sha256 = hashlib.sha256(final_prompt.encode("utf-8")).hexdigest()

        # 13. Sanitized Injector Preview
        injector_preview = {
            "workflow_role": role or "N/A",
            "workflow_profile": profile_key or "N/A",
            "seed": candidate.seed,
            "video_context_frames": candidate.video_context,
            "audio_context_seconds": candidate.audio_context,
            "ref_image_sizing": meta.get("ref_image_size", "default"),
            "prompt_fingerprint": prompt_sha256,
            "resolved_references_count": len(ref_snapshot),
            "speaker_bindings_count": len(spec_obj.bindings),
        }

        # F15-E: adapter coverage is intentionally an early diagnostic
        # snapshot. The final production contract contains the authoritative
        # late-bound coverage used by the submission gate. Expose both with
        # explicit stage names so the inspector cannot present PRE_BIND rows
        # as if they were the final render decision.
        persisted_contract = dict(candidate.production_contract_snapshot_json or {})
        final_coverage: dict[str, Any] = {}
        for check in persisted_contract.get("checks", []):
            if not isinstance(check, dict) or check.get("key") != "H3_PROMPT_SEMANTIC_COVERAGE":
                continue
            evidence = check.get("evidence")
            if isinstance(evidence, dict) and isinstance(evidence.get("coverage_report"), dict):
                final_coverage = dict(evidence["coverage_report"])
                break
        pre_bind_coverage = quality_report.get("h3_prompt_semantic_coverage_pre_bind")
        if not isinstance(pre_bind_coverage, dict):
            pre_bind_coverage = quality_report.get("h3_prompt_semantic_coverage")

        return CandidateInspectorMetadata(
            candidate_id=candidate.id,
            clip_id=clip.id,
            clip_index=clip.clip_index,
            candidate_number=candidate.candidate_number,
            status=candidate.status.value,
            workflow_role=role,
            workflow_profile_key=profile_key,
            seed=candidate.seed,
            story_position=story_position,
            story_authorities=story_authorities,
            creative_director_context=creative_director_context,
            story_packet=story_packet_dict,
            clip_spec=clip_spec_dict,
            quality_report=quality_report,
            repair_history=repair_history,
            speaker_resolutions=speaker_resolutions,
            reference_slots=reference_slots,
            workflow_continuity=workflow_continuity,
            pacing=dict(meta.get("pacing_contract") or {}),
            voice_authority=dict(meta.get("voice_authority") or {}),
            reference_authority=dict(meta.get("reference_authority") or {}),
            audio_contract=dict(meta.get("audio_contract") or {}),
            temporal_contract=dict(meta.get("temporal_contract") or {}),
            output_metadata=dict(candidate.output_metadata_json or {}),
            runtime_geometry=dict(meta.get("runtime_geometry") or {}),
            prompt_blocks=prompt_blocks_data,
            final_prompt=final_prompt,
            prompt_sha256=prompt_sha256,
            injector_preview=injector_preview,
            coverage_stages={
                "PRE_BIND_COVERAGE": dict(pre_bind_coverage)
                if isinstance(pre_bind_coverage, dict)
                else {},
                "FINAL_SUBMISSION_COVERAGE": final_coverage,
            },
            ready_to_render=ready_to_render,
            render_preflight=render_preflight,
            comfyui_effective_input=dict(meta.get("comfyui_effective_input") or {}),
            h3_prompt_provenance=(
                _prompt_provenance
                if isinstance(_prompt_provenance := quality_report.get("h3_prompt_provenance"), dict)
                else {}
            ),
            production_contract={
                **dict(candidate.production_contract_snapshot_json or {}),
                "production_contract_hash": candidate.production_contract_hash,
            },
        )
