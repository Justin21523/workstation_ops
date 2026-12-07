from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate
from h3_studio.domain.enums import (
    CandidateStatus,
    ReferenceSlotKind,
    RenderJobStatus,
    RetryAction,
    SceneTransitionMode,
    WorkflowRole,
)
from h3_studio.domain.invariants import next_candidate_number, resolve_continuation_source
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    CandidateGenerationRequest,
    PreparedCandidateGeneration,
    prepare_candidate_generation,
)
from h3_studio.workflows.injector import (
    ReferenceInjection,
    WorkflowInjector,
)


class CandidateRerollError(ValueError):
    """Raised when a Candidate cannot safely be rerolled."""


def require_fresh_v3_composition_for_rewrite(parent: Candidate) -> None:
    """A V3 REWRITE is never allowed to fall back to a V1/V2 compiler path.

    The current review route owns LLM ClipSpec repair but does not yet own a
    fresh V3 Composer session.  Blocking here is safer than silently issuing
    a changed ClipSpec with the old frozen authority or an older profile.
    """
    profile = (parent.qc_review_json or {}).get("prompt_profile")
    if profile == "h3-timeline-first-hybrid-ref2va-v3":
        raise CandidateRerollError("V3_REWRITE_REPLAN_REQUIRES_FRESH_COMPOSITION")


def production_contract_input_from_parent(parent: Candidate) -> dict[str, object]:
    """The one shared source of truth for a frozen-parent-identity retry's
    production-contract input (T2-H0C).

    Used by BOTH `prepare_candidate_reroll` (REROLL) and the
    SPEAKER_FIX_5CTX retry path (api/routes/overrides.py) -- both are
    architecturally the same shape: they intentionally reuse the parent
    Candidate's exact creative/runtime identity (ClipSpec, prompt,
    references, canonical continuation source) rather than resolving fresh
    current authority, so the parent's own already-evaluated contract
    snapshot IS that request's authoritative input, not a stale copy of
    something else. A genuinely FRESH generation (planning/candidate_adapter.py)
    builds this from current authority directly and never calls this
    function -- the two origins intentionally diverge only where the
    architecture actually requires it (frozen parent identity vs. newly
    resolved authority), never by omission.
    """

    return dict(parent.production_contract_snapshot_json or {})


def quality_gate_json_from_parent(parent: Candidate) -> dict[str, object]:
    """Companion to `production_contract_input_from_parent`: the exact
    persisted mirror of the parent's original quality_gate_json, reused for
    the same frozen-parent-identity retry flows (T2-H0C)."""

    return dict(parent.qc_review_json or {})


def reference_staging_json_from_parent(parent: Candidate) -> dict[str, object]:
    """T2-H0C: a frozen-parent-identity retry (REROLL/SPEAKER_FIX_5CTX)
    reuses the parent's exact resolved references (`_references_from_parent`),
    but without this, it never re-supplied their staging provenance
    (`staged_input_path`/`destination_checksum`) -- so
    `build_voice_authority_evidence`'s real, live VOICE_AUTHORITY check
    could never resolve a primary-voice reference's parity for a retry,
    only for a fresh generation. The parent's own persisted
    `reference_snapshot` already carries each reference's `staging`
    sub-object (set once, at original resolution time); re-project it here
    in the shape `prepare_candidate_generation` expects
    (`{"references": [{"slot_kind", "slot_index", **staging}, ...]}`)."""

    metadata = (parent.workflow_snapshot_json or {}).get("metadata") or {}
    snapshot = metadata.get("reference_snapshot") or []
    references = [
        {
            "slot_kind": item.get("slot_kind"),
            "slot_index": item.get("slot_index"),
            **(item.get("staging") or {}),
        }
        for item in snapshot
        if isinstance(item, dict) and item.get("staging")
    ]
    return {"references": references}


@dataclass(frozen=True, slots=True)
class CandidateRerollRequest:
    parent_candidate_id: uuid.UUID
    seed: int


@dataclass(frozen=True, slots=True)
class FrozenCandidateRetryRequest:
    """A retry that deliberately retains a rejected parent's frozen creative
    authority.  This is intentionally limited to REROLL and SPEAKER_FIX;
    REWRITE must return through normal planning/composition instead."""

    parent_candidate_id: uuid.UUID
    seed: int
    retry_action: RetryAction


@dataclass(frozen=True, slots=True)
class InfrastructureRetryRequest:
    """Retry a failed execution without changing generation authority.

    This is intentionally distinct from a creative reroll: the failed
    Candidate remains immutable evidence, while a new Candidate carries the
    same seed/prompt/references and receives a fresh RenderJob.
    """

    failed_candidate_id: uuid.UUID


def prepare_infrastructure_retry(
    session: Session,
    injector: WorkflowInjector,
    request: InfrastructureRetryRequest,
    *,
    input_root: Path | None = None,
) -> PreparedCandidateGeneration:
    """Prepare a same-seed retry for a failed, artifact-free Candidate.

    Infrastructure execution failure is not a creative reroll.  The parent
    Candidate and its failed RenderJob stay untouched; normal candidate
    preparation creates the next Candidate number and one new RenderJob while
    inheriting the parent's frozen authority through the existing retry
    projections.
    """

    parent = session.get(Candidate, request.failed_candidate_id)
    if parent is None:
        raise CandidateRerollError("failed candidate does not exist")
    if parent.status is not CandidateStatus.FAILED:
        raise CandidateRerollError("infrastructure retry requires a FAILED candidate")
    if parent.clip.canonical_candidate_id is not None:
        raise CandidateRerollError("cannot retry a Candidate on a canonical Clip")
    if any(
        value
        for value in (
            parent.video_path,
            parent.latent_path,
            parent.canonical_video_path,
            parent.canonical_latent_path,
        )
    ):
        raise CandidateRerollError("failed Candidate has output artifacts")
    if any(
        job.status
        in {
            RenderJobStatus.CREATED,
            RenderJobStatus.QUEUED,
            RenderJobStatus.SUBMITTED,
            RenderJobStatus.RUNNING,
            RenderJobStatus.CANCEL_REQUESTED,
            RenderJobStatus.INTERRUPTED,
        }
        for job in parent.render_jobs
    ):
        raise CandidateRerollError("failed Candidate has an active render attempt")
    if not parent.render_jobs or any(job.status is not RenderJobStatus.FAILED for job in parent.render_jobs):
        raise CandidateRerollError("infrastructure retry requires only FAILED render attempts")
    if parent.seed is None:
        raise CandidateRerollError("failed Candidate has no reusable seed")

    metadata = dict((parent.workflow_snapshot_json or {}).get("metadata") or {})
    raw_role = metadata.get("workflow_role")
    workflow_role = WorkflowRole(str(raw_role)) if raw_role else None
    profile = parent.workflow_profile
    if profile is None:
        raise CandidateRerollError("failed Candidate has no workflow profile")
    references = _references_from_parent(parent)
    generation_request = CandidateGenerationRequest(
        clip_id=parent.clip_id,
        workflow_profile_id=profile.id,
        prompt=parent.final_prompt or "",
        seed=parent.seed,
        output_prefix=(
            f"projects/{parent.clip.episode.project.slug}/video/"
            f"clip_{parent.clip.clip_index:03d}/candidate"
        ),
        latent_prefix=f"projects/{parent.clip.episode.project.slug}/latent/clip",
        references=references,
        video_context=parent.video_context,
        audio_context=parent.audio_context,
        ref_image_size=metadata.get("ref_image_size"),
        workflow_set_key=metadata.get("workflow_set_key"),
        workflow_role=workflow_role,
        parent_candidate_id=parent.id,
        clip_spec_json=dict(parent.clip_spec_json or {}),
        prompt_master_version=parent.prompt_master_version,
        manual_override_json=dict(parent.manual_override_json or {}),
        quality_gate_json=quality_gate_json_from_parent(parent),
        reference_staging_json=reference_staging_json_from_parent(parent),
        production_contract_json=production_contract_input_from_parent(parent),
        scene_transition_mode=_scene_transition_mode_from_parent(parent),
        silent_context_profile=metadata.get("silent_context_profile"),
    )
    try:
        return prepare_candidate_generation(session, injector, generation_request, input_root=input_root)
    except (CandidateGenerationError, ValueError, TypeError) as exc:
        raise CandidateRerollError(str(exc)) from exc


@dataclass(frozen=True, slots=True)
class FreshV3RewriteRequest:
    """A semantic rewrite is a new composition, never a frozen retry.

    ``rewritten_spec`` is creative data produced by the normal revision
    authority.  Reference, transition, continuation and workflow authority
    are deliberately *not* accepted from that payload.
    """

    parent_candidate_id: uuid.UUID
    rewritten_spec: object
    seed: int
    composer: object


def prepare_candidate_reroll(
    session: Session,
    injector: WorkflowInjector,
    request: CandidateRerollRequest,
) -> PreparedCandidateGeneration:
    """
    Stage one REROLL Candidate without submitting it to ComfyUI.

    A REROLL preserves the parent's creative/runtime identity:
    ClipSpec, final prompt, workflow profile/version, references,
    context values, prompt-master version, manual overrides and
    exact previous approved canonical continuation source.

    Only the seed and Candidate number change.
    """
    from h3_studio.planning.h3_prompt_v3.apply import uses_v31

    action = RetryAction.REROLL
    parent = session.get(Candidate, request.parent_candidate_id)
    # A speaking-turn Clip rendered with the 22/5 workflow is only accepted again with its typed reason.
    if parent is not None and parent.retry_action is RetryAction.SPEAKER_FIX_5CTX and uses_v31(session, parent.clip_id):
        action = RetryAction.SPEAKER_FIX_5CTX
    return prepare_frozen_candidate_retry(
        session,
        injector,
        FrozenCandidateRetryRequest(
            parent_candidate_id=request.parent_candidate_id,
            seed=request.seed,
            retry_action=action,
        ),
    )


def prepare_candidate_speaker_fix(
    session: Session,
    injector: WorkflowInjector,
    request: CandidateRerollRequest,
) -> PreparedCandidateGeneration:
    """Prepare the one qualified 22/5 execution retry without recomposing."""
    return prepare_frozen_candidate_retry(
        session,
        injector,
        FrozenCandidateRetryRequest(
            parent_candidate_id=request.parent_candidate_id,
            seed=request.seed,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
        ),
    )


async def prepare_fresh_v3_rewrite(
    session: Session,
    injector: WorkflowInjector,
    request: FreshV3RewriteRequest,
) -> PreparedCandidateGeneration:
    """Prepare a fresh V3 rewrite through the ordinary compiler boundary.

    This is intentionally separate from ``prepare_frozen_candidate_retry``:
    a semantic change must obtain a new temporal plan, composition packet and
    frozen draft.  The parent remains immutable rejected evidence.
    """
    from h3_studio.planning.candidate_adapter import build_candidate_generation_request
    from h3_studio.planning.schemas import ClipSpec, StoryPacket
    from h3_studio.production.prompt_composer import COMPOSER_POLICY_TEXT
    from h3_studio.production.reference_authority import (
        ReferenceAuthorityError,
        reference_preset_injections,
        resolve_effective_reference_preset,
        validate_clip_spec_speaker_authority,
    )
    from h3_studio.production.workflow_selection import (
        WorkflowSelectionError,
        resolve_candidate_workflow,
    )
    from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

    parent = session.get(Candidate, request.parent_candidate_id)
    if parent is None:
        raise CandidateRerollError("parent candidate does not exist")
    if parent.status not in {CandidateStatus.REJECTED, CandidateStatus.FAILED}:
        raise CandidateRerollError("rewrite parent must be REJECTED or FAILED")
    # Keep the frozen-retry module structurally independent from the V3
    # Composer implementation: REROLL/SPEAKER_FIX must never acquire a
    # composer import path merely because this sibling rewrite service does.
    v3_profile = "h3-timeline-first-hybrid-ref2va-v3"
    if (parent.qc_review_json or {}).get("prompt_profile") != v3_profile:
        raise CandidateRerollError("fresh rewrite requires a V3 parent candidate")
    if parent.clip.canonical_candidate_id is not None:
        raise CandidateRerollError("clip already has a canonical candidate")
    if request.seed < 0 or request.seed > 2**63 - 1:
        raise CandidateRerollError("rewrite seed must be between 0 and 2**63 - 1")

    # The original server-owned StoryPacket is the only available semantic
    # planning snapshot for an in-Clip rewrite.  It is never taken from the
    # rewrite request.  A later story-level replan will replace it through the
    # normal planning revision path before calling this service.
    packet_payload = (parent.qc_review_json or {}).get("story_packet")
    if not isinstance(packet_payload, dict):
        raise CandidateRerollError("V3 rewrite parent has no server-owned StoryPacket")
    try:
        packet = StoryPacket.model_validate(packet_payload)
        if isinstance(request.rewritten_spec, ClipSpec):
            spec_payload = request.rewritten_spec.model_dump(mode="json")
        elif isinstance(request.rewritten_spec, Mapping):
            spec_payload = dict(request.rewritten_spec)
        else:
            raise ValueError("rewritten ClipSpec must be a mapping")
        spec = ClipSpec.model_validate(
            {key: value for key, value in spec_payload.items() if key in ClipSpec.model_fields}
        )
    except ValueError as exc:
        raise CandidateRerollError("rewrite authority payload is invalid") from exc

    clip = parent.clip
    episode = clip.episode
    try:
        profiles = ensure_builtin_workflow_profiles(session, episode.project)
        selection = resolve_candidate_workflow(
            episode.project,
            episode,
            clip_index=clip.clip_index,
            profiles=profiles,
            session=session,
            retry_action=RetryAction.REWRITE,
            scene_transition_mode=packet.scene_transition_authority,
        )
        preset = resolve_effective_reference_preset(session, episode.project_id, episode=episode)
        validate_clip_spec_speaker_authority(session, preset, spec)
        references = reference_preset_injections(session, preset)
    except (ReferenceAuthorityError, WorkflowSelectionError) as exc:
        raise CandidateRerollError(str(exc)) from exc

    # Candidate-generation independently resolves the approved canonical
    # source.  This preflight gives a clear failure before a new Candidate is
    # persisted and prevents a rejected parent from becoming the load source.
    if clip.clip_index > 1:
        try:
            source = resolve_continuation_source(session, clip)
        except Exception as exc:
            raise CandidateRerollError(f"CANONICAL_SOURCE_LOAD_FAILED: {exc}") from exc
        if source.id == parent.id:
            raise CandidateRerollError("CANONICAL_SOURCE_MISMATCH: rejected Candidate cannot be a load source")

    candidate_number = next_candidate_number(session, clip.id)
    project_slug = episode.project.slug
    generation_request = await build_candidate_generation_request(
        clip_id=clip.id,
        workflow_profile_id=selection.profile.id,
        spec=spec,
        seed=request.seed,
        output_prefix=(f"projects/{project_slug}/video/clip_{clip.clip_index:03d}/candidate_{candidate_number:03d}"),
        latent_prefix=(f"projects/{project_slug}/latent/clip"),
        references=references,
        video_context=22,
        audio_context=22,
        workflow_set_key=selection.workflow_set.key,
        workflow_role=selection.role,
        reference_preset_id=preset.id,
        parent_candidate_id=parent.id,
        retry_action=RetryAction.REWRITE,
        packet=packet,
        prompt_profile=v3_profile,
        v3_composer=request.composer,
        v3_composer_policy_text=COMPOSER_POLICY_TEXT,
        scene_transition_mode=packet.scene_transition_authority,
    )
    try:
        prepared = prepare_candidate_generation(session, injector, generation_request)
    except CandidateGenerationError as exc:
        raise CandidateRerollError(str(exc)) from exc
    if prepared.candidate.parent_candidate_id != parent.id:
        raise CandidateRerollError("rewrite parent provenance was not persisted")
    return prepared


def _scene_transition_mode_from_parent(parent: Candidate) -> SceneTransitionMode | None:
    """Read one server-written transition authority, rejecting conflicting
    persisted mirrors rather than allowing a retry to choose its own mode."""
    quality = dict(parent.qc_review_json or {})
    metadata = dict((parent.workflow_snapshot_json or {}).get("metadata") or {})
    temporal = dict(metadata.get("temporal_contract") or {})
    raw_values = [
        value
        for value in (
            quality.get("scene_transition_authority"),
            temporal.get("scene_transition_authority"),
        )
        if value is not None
    ]
    if not raw_values:
        return None
    try:
        modes = {SceneTransitionMode(str(value)) for value in raw_values}
    except ValueError as exc:
        raise CandidateRerollError("parent has invalid scene transition authority") from exc
    if len(modes) != 1:
        raise CandidateRerollError("parent has conflicting scene transition authority")
    return modes.pop()


def _speaker_fix_profile(session: Session, parent: Candidate) -> tuple[uuid.UUID, WorkflowRole]:
    """Resolve the existing validated SPEAKER_FIX role; never merely inject
    22/5 into a parent 22/22 profile."""
    from h3_studio.production.workflow_selection import (
        WorkflowSelectionError,
        resolve_candidate_workflow,
    )
    from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

    clip = parent.clip
    profiles = ensure_builtin_workflow_profiles(session, clip.episode.project)
    try:
        selection = resolve_candidate_workflow(
            clip.episode.project,
            clip.episode,
            clip_index=clip.clip_index,
            profiles=profiles,
            session=session,
            retry_action=RetryAction.SPEAKER_FIX_5CTX,
            scene_transition_mode=_scene_transition_mode_from_parent(parent),
        )
    except WorkflowSelectionError as exc:
        raise CandidateRerollError(str(exc)) from exc
    if selection.role is not WorkflowRole.SPEAKER_FIX:
        raise CandidateRerollError("Speaker Fix did not resolve the SPEAKER_FIX workflow role")
    return selection.profile.id, selection.role


def prepare_frozen_candidate_retry(
    session: Session,
    injector: WorkflowInjector,
    request: FrozenCandidateRetryRequest,
) -> PreparedCandidateGeneration:
    """Prepare one bounded frozen-authority retry without external submission.

    The normal Candidate-generation boundary re-runs the strict server-side
    V3/H0A contract audit.  Therefore a stale frozen draft, changed ClipSpec,
    ReferenceAuthority, scene transition, or canonical continuation source
    fails before a workflow can be submitted.
    """
    if request.retry_action not in {RetryAction.REROLL, RetryAction.SPEAKER_FIX_5CTX}:
        raise CandidateRerollError("frozen retry only supports REROLL or SPEAKER_FIX_5CTX")

    parent = session.get(
        Candidate,
        request.parent_candidate_id,
    )

    if parent is None:
        raise CandidateRerollError("parent candidate does not exist")

    if parent.status not in {
        CandidateStatus.REJECTED,
        CandidateStatus.FAILED,
    }:
        raise CandidateRerollError(
            "parent candidate must be REJECTED or FAILED "
            f"before reroll; found {parent.status.value}"
        )

    if parent.canonical_video_path is not None or (parent.canonical_latent_path is not None):
        raise CandidateRerollError("reroll parent must not own canonical artifacts")

    clip = parent.clip

    # The rejected Candidate is creative provenance only.  For CONTINUE the
    # load source is independently resolved from the previous approved Clip;
    # validating it here gives the API a deterministic error before any new
    # Candidate or ComfyUI request is created.
    if clip.clip_index > 1:
        try:
            source = resolve_continuation_source(session, clip)
        except Exception as exc:
            raise CandidateRerollError(
                f"CANONICAL_SOURCE_LOAD_FAILED: {exc}"
            ) from exc
        if source.id == parent.id:
            raise CandidateRerollError(
                "CANONICAL_SOURCE_MISMATCH: rejected Candidate cannot be a load source"
            )
        latent_path = source.canonical_latent_path or source.latent_path
        if not latent_path:
            raise CandidateRerollError("CANONICAL_SOURCE_LOAD_FAILED: approved source has no latent")
        if not Path(latent_path).is_file():
            raise CandidateRerollError(
                "CANONICAL_SOURCE_LOAD_FAILED: approved source latent does not exist"
            )

    if clip.canonical_candidate_id is not None:
        raise CandidateRerollError("clip already has a canonical candidate")

    if parent.final_prompt is None or not (parent.final_prompt.strip()):
        raise CandidateRerollError("parent candidate has no final prompt")

    if parent.workflow_profile_id is None:
        raise CandidateRerollError("parent candidate has no workflow profile")

    profile = parent.workflow_profile

    if profile is None:
        raise CandidateRerollError("parent workflow profile does not exist")

    if (
        parent.workflow_profile_version is None
        or profile.version != parent.workflow_profile_version
    ):
        raise CandidateRerollError(
            "parent workflow profile version is no longer the active stored version"
        )

    if request.seed < 0 or request.seed > 2**63 - 1:
        raise CandidateRerollError("reroll seed must be between 0 and 2**63 - 1")

    if parent.seed is not None and request.seed == parent.seed:
        raise CandidateRerollError("reroll seed must differ from parent seed")

    references = _references_from_parent(parent)
    scene_transition_mode = _scene_transition_mode_from_parent(parent)

    workflow_profile_id = parent.workflow_profile_id
    workflow_role: WorkflowRole | None = None
    video_context = parent.video_context
    audio_context = parent.audio_context
    if request.retry_action is RetryAction.SPEAKER_FIX_5CTX:
        workflow_profile_id, workflow_role = _speaker_fix_profile(session, parent)
        video_context, audio_context = (5 if parent.video_context == 5 else 22), 5

    candidate_number = next_candidate_number(
        session,
        clip.id,
    )

    project_slug = clip.episode.project.slug

    generation_request = CandidateGenerationRequest(
        clip_id=clip.id,
        workflow_profile_id=workflow_profile_id,
        prompt=parent.final_prompt,
        seed=request.seed,
        output_prefix=(
            f"projects/{project_slug}/video/"
            f"clip_{clip.clip_index:03d}/"
            f"candidate_{candidate_number:03d}"
        ),
        latent_prefix=(f"projects/{project_slug}/latent/clip"),
        references=references,
        video_context=video_context,
        audio_context=audio_context,
        workflow_role=workflow_role,
        parent_candidate_id=parent.id,
        retry_action=request.retry_action,
        clip_spec_json=dict(parent.clip_spec_json or {}),
        prompt_master_version=(parent.prompt_master_version),
        manual_override_json=dict(parent.manual_override_json or {}),
        reference_staging_json=reference_staging_json_from_parent(parent),
        # T2-H0C: shared with the SPEAKER_FIX_5CTX retry path (see
        # production_contract_input_from_parent's docstring) rather than
        # duplicated inline -- both are the same frozen-parent-identity
        # retry shape.
        production_contract_json=production_contract_input_from_parent(parent),
        # LF2-R4T-F15-G-P2.2 Stage 3: quality_gate_json was never carried
        # forward from the parent, so prepare_candidate_generation's strict
        # contract build (candidate_generation.py's
        # `quality_gate=request.quality_gate_json`) always saw an empty
        # dict on reroll -- harmless for a simple single-turn candidate
        # (few/no coverage obligations), but a MULTI_TURN_ARC candidate's
        # SPEAKER_VOICE_MOUTH_IDENTITY coverage obligations (and the voice-
        # authority/runtime-parity checks that read the same payload) then
        # had nothing to validate against and failed outright. qc_review_json
        # is the exact persisted mirror of the parent's original
        # quality_gate_json (candidate_generation.py:
        # ``qc_review_json=dict(request.quality_gate_json)``), so this
        # reroll -- like every other field here -- reuses the parent's real
        # value rather than inventing one.
        quality_gate_json=quality_gate_json_from_parent(parent),
        scene_transition_mode=scene_transition_mode,
    )

    # A recompiled prompt revision (r5-v3.1) replaces the parent's frozen prompt for later rerolls.
    from h3_studio.planning.h3_prompt_v3.apply import apply_revision, needs_rebase, stage

    revision = needs_rebase(session, parent)
    if revision is not None:
        try:
            generation_request = stage(session, apply_revision(session, generation_request, revision))
        except ValueError as exc:
            raise CandidateRerollError(str(exc)) from exc

    try:
        prepared = prepare_candidate_generation(
            session,
            injector,
            generation_request,
        )
    except CandidateGenerationError as exc:
        raise CandidateRerollError(str(exc)) from exc

    candidate = prepared.candidate

    if candidate.parent_candidate_id != parent.id:
        raise CandidateRerollError("reroll parent provenance was not persisted")

    if candidate.retry_action is not request.retry_action:
        raise CandidateRerollError("frozen retry action provenance was not persisted")

    return prepared


def _references_from_parent(
    parent: Candidate,
) -> tuple[ReferenceInjection, ...]:
    snapshot = parent.workflow_snapshot_json or {}

    metadata = snapshot.get("metadata")

    if not isinstance(metadata, dict):
        raise CandidateRerollError("parent workflow snapshot has no metadata")

    raw_references = metadata.get("references")

    if not isinstance(raw_references, list):
        raise CandidateRerollError("parent workflow snapshot has no reference metadata")

    references: list[ReferenceInjection] = []

    for raw in raw_references:
        if not isinstance(raw, dict):
            raise CandidateRerollError("parent reference metadata is invalid")

        kind = raw.get("kind")
        slot = raw.get("slot")
        path = raw.get("path")

        if not isinstance(kind, str) or not isinstance(slot, int) or not isinstance(path, str):
            raise CandidateRerollError("parent reference metadata is invalid")

        snapshot_item = next(
            (
                item
                for item in (metadata.get("reference_snapshot") or [])
                if isinstance(item, dict)
                and item.get("slot_kind") == kind
                and item.get("slot_index") == slot
            ),
            {},
        )
        try:
            reference = ReferenceInjection(
                slot_kind=ReferenceSlotKind(kind),
                slot_index=slot,
                input_path=path,
                reference_id=snapshot_item.get("reference_id"),
                reference_version=snapshot_item.get("reference_version"),
                checksum=snapshot_item.get("checksum"),
                subject_id=snapshot_item.get("subject_id"),
                subject_key=snapshot_item.get("subject_key"),
                entity_id=snapshot_item.get("entity_id"),
                entity_key=snapshot_item.get("entity_key"),
                speaker_id=snapshot_item.get("speaker_id"),
                speaker_key=snapshot_item.get("speaker_key"),
                is_primary_voice=bool(snapshot_item.get("is_primary_voice", False)),
                is_auxiliary=bool(snapshot_item.get("is_auxiliary", False)),
            )
        except (ValueError, TypeError) as exc:
            raise CandidateRerollError("parent reference metadata is invalid") from exc

        references.append(reference)

    if not references and not ((parent.qc_review_json or {}).get("v31") or {}).get("empty_scene"):
        raise CandidateRerollError("parent candidate has no reusable references")

    return tuple(references)
