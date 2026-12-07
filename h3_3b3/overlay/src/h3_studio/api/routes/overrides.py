from __future__ import annotations

import secrets
import uuid

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from h3_studio.db.models import Candidate
from h3_studio.domain.enums import CandidateStatus, RetryAction
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.h3_prompt_v3.apply import maybe_apply_v31, uses_v31
from h3_studio.planning.h3_prompt_v3.budget import compiler_owns_timing
from h3_studio.planning.schemas import ExecutableClipSpec
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    CandidateGenerationRequest,
    prepare_candidate_generation,
)
from h3_studio.production.candidate_retry import (
    production_contract_input_from_parent,
    quality_gate_json_from_parent,
    reference_staging_json_from_parent,
)
from h3_studio.production.workflow_selection import (
    WorkflowSelectionError,
    resolve_candidate_workflow,
)
from h3_studio.workflows.injector import ReferenceInjection, WorkflowInjector
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

router = APIRouter(prefix="/review/candidates", tags=["review"])

_FORBIDDEN = {
    "bindings",
    "speaker_key",
    "subject_index",
    "picture_slot_indexes",
    "audio_slot_index",
    "reference_ids",
    "references",
    "workflow",
    "workflow_json",
    "latent_path",
    "canonical_source",
    "canonical_candidate_id",
}


class CandidateOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    overrides: dict[str, object] = Field(default_factory=dict)
    seed: int | None = Field(default=None, ge=0, le=2**63 - 1)
    video_context: int | None = Field(default=None, ge=0)
    audio_context: int | None = Field(default=None, ge=0)
    retry_action: RetryAction = RetryAction.MANUAL_EDIT

    @model_validator(mode="after")
    def require_change(self) -> CandidateOverrideRequest:
        if self.retry_action is RetryAction.REROLL:
            raise ValueError("REROLL must use the dedicated reroll action")
        if self.retry_action is RetryAction.SPEAKER_FIX_5CTX:
            if self.overrides or self.video_context is not None or self.audio_context != 5:
                raise ValueError("SPEAKER_FIX_5CTX only changes audio context to 5")
            return self
        if (
            not self.overrides
            and self.seed is None
            and self.video_context is None
            and self.audio_context is None
        ):
            raise ValueError("at least one semantic or creative override is required")
        return self


class CandidateOverrideResponse(BaseModel):
    candidate_id: uuid.UUID
    render_job_id: uuid.UUID
    candidate_number: int
    prompt_master_version: str | None
    candidate_status: CandidateStatus


@router.post(
    "/{candidate_id}/override",
    response_model=CandidateOverrideResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_candidate_override(
    candidate_id: uuid.UUID, payload: CandidateOverrideRequest, request: Request
) -> CandidateOverrideResponse:
    invalid = sorted(set(payload.overrides).intersection(_FORBIDDEN))
    if invalid:
        raise HTTPException(
            status_code=422, detail=f"override contains protected fields: {', '.join(invalid)}"
        )
    with request.app.state.session_factory() as session:
        parent = session.get(Candidate, candidate_id)
        if parent is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        if parent.status not in {CandidateStatus.REJECTED, CandidateStatus.FAILED}:
            raise HTTPException(
                status_code=409, detail="only rejected or failed candidates can be overridden"
            )
        try:
            snapshot = parent.workflow_snapshot_json.get("metadata", {})
            raw_refs = snapshot.get("reference_snapshot", []) if isinstance(snapshot, dict) else []
            references = tuple(ReferenceInjection.model_validate(item) for item in raw_refs)
            if not references:
                raise CandidateGenerationError("parent candidate has no reference snapshot")
            profile = parent.workflow_profile
            if profile is None:
                raise CandidateGenerationError("parent candidate has no workflow profile")
            if payload.retry_action is RetryAction.SPEAKER_FIX_5CTX:
                if parent.final_prompt is None or parent.seed is None:
                    raise CandidateGenerationError(
                        "Speaker Fix parent is missing immutable prompt or seed"
                    )
                profiles = ensure_builtin_workflow_profiles(session, parent.clip.episode.project)
                selection = resolve_candidate_workflow(
                    parent.clip.episode.project,
                    parent.clip.episode,
                    clip_index=parent.clip.clip_index,
                    profiles=profiles,
                    session=session,
                    retry_action=RetryAction.SPEAKER_FIX_5CTX,
                )
                generation = CandidateGenerationRequest(
                    clip_id=parent.clip_id,
                    workflow_profile_id=selection.profile.id,
                    prompt=parent.final_prompt,
                    seed=parent.seed,
                    output_prefix=f"h3_studio/speaker-fix/clip_{parent.clip.clip_index:03d}",
                    latent_prefix="h3_studio/speaker-fix/latents",
                    references=references,
                    video_context=22,
                    audio_context=5,
                    ref_image_size=(
                        snapshot.get("ref_image_size") if isinstance(snapshot, dict) else None
                    ),
                    workflow_set_key=selection.workflow_set.key,
                    workflow_role=selection.role,
                    parent_candidate_id=parent.id,
                    retry_action=RetryAction.SPEAKER_FIX_5CTX,
                    clip_spec_json=dict(parent.clip_spec_json or {}),
                    prompt_master_version=parent.prompt_master_version,
                    manual_override_json={
                        "parent_candidate_id": str(parent.id),
                        "retry_action": RetryAction.SPEAKER_FIX_5CTX.value,
                        "protected_contract": (
                            "same_prompt_spec_seed_references_and_canonical_source"
                        ),
                    },
                    # T2-H0C: this request previously carried NO contract
                    # input at all -- production/candidate_generation.py's
                    # strict contract evaluation is no longer skippable by
                    # omission (see its own T2-H0C note), so a
                    # frozen-parent-identity retry like this one must
                    # supply its contract input the same way REROLL does:
                    # from the parent's own already-evaluated authority,
                    # via the one shared helper both flows use.
                    production_contract_json=production_contract_input_from_parent(parent),
                    quality_gate_json=quality_gate_json_from_parent(parent),
                    reference_staging_json=reference_staging_json_from_parent(parent),
                )
            else:
                spec = ExecutableClipSpec.model_validate({**parent.clip_spec_json, **payload.overrides})
                with compiler_owns_timing(uses_v31(session, parent.clip_id)):
                    generation = await build_candidate_generation_request(
                        clip_id=parent.clip_id,
                        workflow_profile_id=profile.id,
                        spec=spec,
                        seed=payload.seed if payload.seed is not None else secrets.randbelow(2**63),
                        output_prefix=f"h3_studio/override/clip_{parent.clip.clip_index:03d}",
                        latent_prefix="h3_studio/override/latents",
                        references=references,
                        video_context=(
                            payload.video_context
                            if payload.video_context is not None
                            else parent.video_context
                        ),
                        audio_context=(
                            payload.audio_context
                            if payload.audio_context is not None
                            else parent.audio_context
                        ),
                        retry_action=payload.retry_action,
                        manual_override_json={
                            "parent_candidate_id": str(parent.id),
                            "retry_action": payload.retry_action.value,
                            "overrides": payload.overrides,
                            "semantic_controls": {
                                "video_context": payload.video_context,
                                "audio_context": payload.audio_context,
                            },
                        },
                    )
                generation = maybe_apply_v31(session, generation)
            prepared = prepare_candidate_generation(
                session,
                WorkflowInjector(
                    WorkflowTemplateLoader(
                        request.app.state.settings.resolved_workflow_template_root
                    ),
                    ManifestRegistry.load_builtin(),
                ),
                generation,
            )
        except (ValueError, CandidateGenerationError, WorkflowSelectionError) as exc:
            detail = exc.detail() if isinstance(exc, CandidateGenerationError) and exc.code else str(exc)
            raise HTTPException(status_code=422, detail=detail) from exc
        return CandidateOverrideResponse(
            candidate_id=prepared.candidate.id,
            render_job_id=prepared.render_job.id,
            candidate_number=prepared.candidate.candidate_number,
            prompt_master_version=prepared.candidate.prompt_master_version,
            candidate_status=prepared.candidate.status,
        )
