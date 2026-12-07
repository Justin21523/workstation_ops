"""Single backend review command boundary for desktop and channel clients."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select

from h3_studio.db.models import (
    Candidate,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
    ProductionCommand,
)
from h3_studio.domain.enums import RetryAction, SilentSpeechClassification
from h3_studio.notifications import update_candidate_review_lifecycle
from h3_studio.production.audio_policy import evaluate_silent_canonical_safety
from h3_studio.production.candidate_approval import (
    CandidateApprovalObservation,
    approve_candidate,
)
from h3_studio.production.candidate_review import reject_candidate
from h3_studio.production.canonical_storage import CanonicalStorage
from h3_studio.production.ending_state import (
    EndingStateProvenance,
    build_planned_ending_state,
    resolve_continuation_ending_projection,
)
from h3_studio.production.rejection_contract import (
    normalize_rejection_reason,
    rejection_indicates_unwanted_speech,
)
from h3_studio.production.review_evidence import ReviewEvidence, persist_review_evidence
from h3_studio.production.stages import ProductionStage, touch_command

# LF2-R4T-F15-G-P2.2: bounded immediate-retry budget for a Phase-B
# continuation call classified IMMEDIATE_TRANSIENT_RETRY (production/
# retry_disposition.py). Never applies to deterministic failures. Kept as
# a small literal constant -- promote to an AppSettings field if a real
# transient-failure rate in production ever justifies tuning it.
MAX_IMMEDIATE_TRANSIENT_RETRY_ATTEMPTS = 2


def _check_silent_canonical_safety(
    candidate: Candidate, review_evidence: ReviewEvidence | None
) -> None:
    """F8 Section 6: block approval of a SILENT Candidate whose raw latent has
    unexpected recognizable speech, unless a human override or a validated
    silent-safe continuation profile is present.  Making the delivery
    artifact silent later does NOT prove the raw continuation latent is
    speech-clean, so this check runs before ``approve_candidate``.
    """
    clip_spec = candidate.clip_spec_json or {}
    if clip_spec.get("dialogue_turns"):
        return  # not a SILENT clip; adherence, not canonical safety, applies
    report = (candidate.qc_review_json or {}).get("candidate_quality_report") or {}
    component = (report.get("components") or {}).get("speech_adherence") or {}
    classification_raw = component.get("classification")
    qc_status = component.get("status")
    if not classification_raw:
        raise ReviewCommandError(
            "SILENT_SPEECH_QC_REQUIRED: completed speech QC evidence is required before approval"
        )
    try:
        classification = SilentSpeechClassification(classification_raw)
    except ValueError:
        raise ReviewCommandError(
            "SILENT_SPEECH_QC_REQUIRED: speech QC classification is invalid"
        ) from None
    from h3_studio.production.audio_policy import SILENT_SAFE_AUDIO_CONTEXT

    # F15-G2 Q7 resumption: honest capability signal, never a Q7-specific
    # special case -- VIDEO_ONLY_AUDIO_RESET (workflows/silent_profiles.py::
    # apply_video_only_context, empirically qualified by the AA-2A render)
    # only needs the candidate's own VIDEO artifact, which every rendered
    # candidate pending review already has.
    video_only_reset_supported = bool(candidate.video_path)

    decision = evaluate_silent_canonical_safety(
        speech_classification=classification,
        qc_status=qc_status,
        silent_safe_profile_available=SILENT_SAFE_AUDIO_CONTEXT is not None,
        human_override=bool(
            review_evidence and review_evidence.silent_canonical_safety_override
        ),
        video_only_reset_supported=video_only_reset_supported,
    )
    if not decision.safe:
        raise ReviewCommandError(
            f"{decision.blocking_code}: {decision.reason} "
            "(requires silent_canonical_safety_override=true with explicit human review)"
        )
    if decision.raw_audio_continuation_authority == "FORBIDDEN":
        # Persist the restriction as evidence on the candidate itself so a
        # later continuation-source resolution can enforce it structurally
        # -- never inferred at generation time from which artifacts happen
        # to be missing.
        candidate.qc_review_json = {
            **(candidate.qc_review_json or {}),
            "canonical_continuation_restriction": {
                "raw_audio_continuation_authority": decision.raw_audio_continuation_authority,
                "required_continuation_context_strategy": (
                    decision.required_continuation_context_strategy
                ),
                "reason": decision.reason,
            },
        }


class ReviewCommandError(ValueError):
    pass


def _sha256_file(path: Any) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _logical_review_evidence_snapshot(evidence: ReviewEvidence | None) -> dict[str, Any] | None:
    """Return the idempotency-relevant review evidence, excluding receipt time.

    ``reviewed_at`` is immutable receipt metadata, not a statement about the
    candidate's canonical ending/events. Keeping it out of the existing
    ProductionCommand payload fingerprint permits an exact HTTP retry while
    still detecting any materially different authority payload.
    """
    if evidence is None:
        return None
    snapshot = evidence.to_snapshot()
    snapshot.pop("reviewed_at", None)
    return snapshot


async def execute_review_command(
    request: Any,
    candidate_id: uuid.UUID,
    *,
    action: str,
    actual_ending_state: dict[str, Any] | None = None,
    checklist: dict[str, bool] | None = None,
    review_evidence: ReviewEvidence | None = None,
    reason: str | None = None,
    notes: str | None = None,
    idempotency_key: str | None = None,
    source: str = "API",
    execute_phase_b: bool = True,
    retry_action: RetryAction | None = None,
) -> dict[str, Any]:
    """Apply a review decision, then hand off to the shared auto orchestrator.

    The decision transaction is committed before Phase B.  Consequently a
    planning/render failure cannot undo an approval or rejection.
    """
    if action not in {"approve", "reject"}:
        raise ReviewCommandError("unsupported review action")
    if action == "reject" and reason:
        reason = "; ".join(
            item
            for item in (normalize_rejection_reason(part) for part in reason.split(";"))
            if item
        )
        if not reason:
            raise ReviewCommandError("rejection reason is required")
    if action == "reject" and review_evidence is None:
        # Reject is also a human review decision.  Persist a structured receipt
        # even when the caller only supplied checkbox reasons; absence of
        # ending/event confirmation is intentional for a rejection.
        review_evidence = ReviewEvidence(
            candidate_id=str(candidate_id),
            qc_results=dict(checklist or {}),
            notes=notes or reason,
        )
    if action == "approve" and review_evidence is None:
        if actual_ending_state:
            review_evidence = ReviewEvidence(
                candidate_id=str(candidate_id),
                ending_confirmation="EDITED_ACTUAL",
                actual_ending_state=dict(actual_ending_state),
                actual_first_speaker=None,
                actual_last_speaker=None,
            )
        elif checklist and checklist.get("ending_matches_planned") is True:
            # This is an explicit fast-path operator action, not an inference.
            review_evidence = ReviewEvidence(
                candidate_id=str(candidate_id),
                ending_confirmation="MATCHES_PLANNED",
                exit_condition_met=bool(checklist.get("exit_condition_met")),
            )
        else:
            raise ReviewCommandError(
                "REVIEW_ENDING_NOT_CONFIRMED: explicitly confirm the rendered ending"
            )
    if (
        action in {"approve", "reject"}
        and review_evidence is not None
        and review_evidence.candidate_id != str(candidate_id)
    ):
        raise ReviewCommandError("REVIEW_EVIDENCE_CANDIDATE_MISMATCH")
    if action == "approve" and review_evidence is not None and not review_evidence.can_approve:
        raise ReviewCommandError("REVIEW_ENDING_NOT_CONFIRMED")
    factory = request.app.state.session_factory
    settings = request.app.state.settings
    key = idempotency_key or f"review-{action}:{candidate_id}"
    phase_b_retry = False
    phase_a_needed = True
    dialogue_continuation_advanced = False
    phase_b_claimed_by_request = False
    status_value = "approved" if action == "approve" else "rejected"
    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise ReviewCommandError("candidate does not exist")
        episode_id = candidate.clip.episode_id
        payload_hash = hashlib.sha256(
            json.dumps(
                {
                    "action": action,
                    "candidate_id": str(candidate_id),
                    "ending": actual_ending_state,
                    "checklist": checklist,
                    "review_evidence": _logical_review_evidence_snapshot(review_evidence),
                    "reason": reason,
                    "notes": notes,
                    "retry_action": retry_action.value if retry_action else None,
                },
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
        # A rejected Candidate owns exactly one regeneration handoff.  The
        # reason/checklist payload is evidence, not an idempotency identity;
        # changing a checkbox must never create an orphan command.
        phase_b_key = (
            f"advance-after-approval:{candidate_id}"
            if action == "approve"
            else f"regenerate-after-rejection:{candidate_id}"
        )
        command = session.scalar(
            select(ProductionCommand).where(ProductionCommand.idempotency_key == key)
        )
        if command is not None:
            # An identical HTTP retry is safe to resume/idempotently report.
            # A materially different approval payload after canonicalization
            # must not be silently treated as though its new evidence was
            # applied. The existing command payload hash is the established
            # idempotency fingerprint; no second idempotency mechanism is
            # introduced here. Reject evidence intentionally retains its
            # existing one-regeneration semantics and is out of this narrow
            # approval-authority check.
            if (
                action == "approve"
                and candidate.status.value == "APPROVED"
                and command.payload_hash
                and command.payload_hash != payload_hash
            ):
                raise ReviewCommandError(
                    "CONFLICTING_APPROVAL_RETRY: Candidate is already approved, but this "
                    "request has different authoritative review evidence. Canonical evidence "
                    "is immutable; submit a new Candidate/Clip revision instead."
                )
            phase_b_retry = command.status in {"PHASE_B_FAILED", "FAILED", "FAILED_RETRYABLE"}
        else:
            command = ProductionCommand(
                episode_id=episode_id,
                project_id=candidate.clip.episode.project_id,
                candidate_id=candidate_id,
                command_type=action.upper(),
                idempotency_key=key,
                source=source,
                payload_hash=payload_hash,
                status="STARTED",
                scope_snapshot_json={
                    "project_id": str(candidate.clip.episode.project_id),
                    "episode_id": str(candidate.clip.episode_id),
                    "clip_id": str(candidate.clip_id),
                    "candidate_id": str(candidate_id),
                    "beat_id": str(candidate.clip.beat_id) if candidate.clip.beat_id else None,
                },
            )
            session.add(command)
            session.flush()
        if phase_b_retry:
            phase_a_needed = False
        elif action == "approve":
            if candidate.status.value == "APPROVED":
                phase_a_needed = False
                command.status = "PHASE_A_COMMITTED"
            else:
                # 1. Determine actual ending state
                confirmation_mode = (
                    "HUMAN_EDITED"
                    if review_evidence and review_evidence.ending_confirmation == "EDITED_ACTUAL"
                    else "HUMAN_CONFIRMED_RENDERED"
                )
                final_ending_state = dict(
                    (review_evidence.actual_ending_state if review_evidence else None) or {}
                )
                # LF2-R4T-F15-G: an explicit EDITED_ACTUAL submission is real
                # per-field human evidence; a bare MATCHES_PLANNED approval
                # (below) is not -- it only proves the candidate as a whole
                # was accepted, not that every planned field was observed.
                ending_state_provenance = (
                    EndingStateProvenance.HUMAN_CONFIRMED if final_ending_state else None
                )
                if (
                    not final_ending_state
                    and review_evidence
                    and review_evidence.ending_confirmation == "MATCHES_PLANNED"
                ):
                    try:
                        from h3_studio.planning.schemas import ExecutableClipSpec

                        final_ending_state = build_planned_ending_state(
                            ExecutableClipSpec.model_validate(candidate.clip_spec_json or {})
                        )
                        ending_state_provenance = EndingStateProvenance.PLANNED
                    except Exception:
                        # Historical Candidates may not have structured
                        # ending fields; the fallback below remains readable.
                        final_ending_state = {}
                if not final_ending_state:
                    try:
                        planned_spec = candidate.clip_spec_json or {}
                        from h3_studio.planning.schemas import ExecutableClipSpec

                        final_ending_state = build_planned_ending_state(
                            ExecutableClipSpec.model_validate(planned_spec)
                        )
                        ending_state_provenance = EndingStateProvenance.PLANNED
                    except Exception as exc:
                        # Candidates created before the structured ending
                        # contract may contain only the legacy ending
                        # description. Preserve their reviewability while
                        # still writing the complete evidence shape; new
                        # planning paths populate the richer schema before
                        # render.
                        legacy = candidate.clip.expected_ending_state_json or {}
                        final_ending_state = {
                            "description": str(
                                legacy.get("description")
                                or planned_spec.get("ending_state")
                                or legacy.get("description", "")
                            ),
                            "character_states": dict(legacy.get("character_states") or {}),
                            "environment_state": dict(legacy.get("environment_state") or {}),
                            "camera_state": dict(legacy.get("camera_state") or {}),
                            "story_state": dict(legacy.get("story_state") or {}),
                            "continuity_notes": str(legacy.get("continuity_notes") or ""),
                            "speaker_boundary": dict(legacy.get("speaker_boundary") or {}),
                            # Forensic-only: raw exception text, never authority.
                            # Never read this key as story/environment fact --
                            # filter_environment_authority() drops it before
                            # any prompt-building code sees this dict.
                            "_debug_legacy_validation_error": str(exc)[:240],
                        }
                        ending_state_provenance = EndingStateProvenance.LEGACY_UNRESOLVED
                    final_ending_state["confirmation_mode"] = confirmation_mode
                    final_ending_state["source_candidate_id"] = str(candidate.id)
                    final_ending_state["confirmed_at"] = datetime.now().isoformat()
                else:
                    final_ending_state.setdefault("confirmation_mode", confirmation_mode)
                    final_ending_state.setdefault("source_candidate_id", str(candidate.id))
                    final_ending_state.setdefault("confirmed_at", datetime.now().isoformat())

                # LF2-R4T-F15-G: never let a contradictory final_ending_state
                # (e.g. "mouths closed" next to an active/open-mouth speaker)
                # be written as canonical actual evidence. Strip the disputed
                # speaker/mouth authority instead of guessing a side; record
                # honest per-field provenance either way.
                spec_json = candidate.clip_spec_json or {}
                dialogue_turns = spec_json.get("dialogue_turns") or []
                bindings_payload = spec_json.get("bindings") or []
                try:
                    from h3_studio.production.speaker_binding import SpeakerBinding

                    resolved_bindings = tuple(
                        SpeakerBinding.model_validate(item) for item in bindings_payload
                    )
                except Exception:
                    resolved_bindings = ()
                final_ending_state, ending_state_provenance = resolve_continuation_ending_projection(
                    final_ending_state,
                    dialogue_turns=dialogue_turns,
                    speech_mode="DIALOGUE" if dialogue_turns else "SILENT",
                    bindings=resolved_bindings,
                    source_provenance=ending_state_provenance or EndingStateProvenance.PLANNED,
                )
                final_ending_state["ending_state_provenance"] = ending_state_provenance.value

                # Planned and actual ending are separate authority objects.
                # The fast path is still a human action, but its evidence must
                # identify the rendered artifact it confirmed.
                planned_state = dict(candidate.clip.expected_ending_state_json or {})
                planned_hash = hashlib.sha256(
                    json.dumps(planned_state, sort_keys=True, default=str).encode()
                ).hexdigest()
                output_metadata = dict(candidate.output_metadata_json or {})
                video_artifact = output_metadata.get("video_artifact")
                rendered_sha = (
                    video_artifact.get("sha256")
                    if isinstance(video_artifact, dict)
                    else None
                )
                if rendered_sha is None and candidate.video_path:
                    try:
                        rendered_path = CanonicalStorage.from_settings(
                            settings, project=candidate.clip.episode.project
                        ).resolve_candidate_artifact(candidate.video_path)
                        rendered_sha = _sha256_file(rendered_path)
                    except (OSError, ValueError):
                        rendered_sha = None
                continuity_frames = output_metadata.get("continuity_frames")
                final_frame_sha = None
                if isinstance(continuity_frames, dict):
                    final_frame_sha = continuity_frames.get("last_frame_sha256")
                if candidate.production_contract_snapshot_json and (
                    not rendered_sha or not final_frame_sha
                ):
                    # A transient extraction failure at render time (e.g. the
                    # ComfyUI output was not yet fully flushed) can leave
                    # frame_evidence_status=FAILED with an otherwise-valid raw
                    # video already on disk. One real re-extraction attempt,
                    # re-deriving evidence from the actual rendered file
                    # (never fabricated), before failing closed.
                    from h3_studio.production.candidate_generation import (
                        recompute_candidate_continuity_frames,
                    )

                    retried = recompute_candidate_continuity_frames(
                        candidate,
                        output_root=settings.resolved_comfyui_output_root,
                        evidence_root=settings.resolved_project_root / "candidate_evidence",
                    )
                    if retried is not None and retried.get("frame_evidence_status") == "COMPLETE":
                        output_metadata = {**output_metadata, **retried}
                        candidate.output_metadata_json = output_metadata
                        rendered_sha = retried.get("rendered_video_sha256") or rendered_sha
                        final_frame_sha = retried.get("final_frame_sha256")

                if candidate.production_contract_snapshot_json and (
                    not rendered_sha or not final_frame_sha
                ):
                    raise ReviewCommandError(
                        "ENDING_EVIDENCE_INCOMPLETE: rendered video and final-frame evidence are required"
                    )
                final_ending_state["evidence"] = {
                    "source_candidate_id": str(candidate.id),
                    "confirmation_mode": final_ending_state.get(
                        "confirmation_mode", confirmation_mode
                    ),
                    "planned_ending_sha256": planned_hash,
                    "rendered_video_sha256": rendered_sha,
                    "final_frame_sha256": final_frame_sha,
                }

                # Proposed events are preserved in the Candidate snapshot, but
                # only explicit review evidence can advance canonical progress.
                confirmed_events = list(review_evidence.confirmed_event_ids) if review_evidence else []
                exit_met = review_evidence.exit_condition_met if review_evidence else False

                if phase_a_needed:
                    _check_silent_canonical_safety(candidate, review_evidence)
                    approved = approve_candidate(
                        session,
                        CanonicalStorage.from_settings(settings, project=candidate.clip.episode.project),
                        candidate_id,
                        observation=CandidateApprovalObservation(
                            actual_ending_state=final_ending_state,
                            actual_first_speaker=(
                                review_evidence.actual_first_speaker
                                if review_evidence and review_evidence.actual_first_speaker
                                else candidate.clip.expected_first_speaker
                            ),
                            actual_last_speaker=(
                                review_evidence.actual_last_speaker
                                if review_evidence and review_evidence.actual_last_speaker
                                else candidate.clip.expected_last_speaker
                            ),
                            confirmed_completed_events=tuple(confirmed_events),
                            exit_condition_met=exit_met,
                            confirmation_mode=confirmation_mode,
                            confirmed_memory_deltas=(
                                review_evidence.confirmed_memory_deltas if review_evidence else ()
                            ),
                        ),
                    )
                    if review_evidence is not None:
                        persist_review_evidence(session, review_evidence)
                    continuation_segment = session.scalar(
                        select(DialogueContinuationSegmentRecord).where(
                            DialogueContinuationSegmentRecord.clip_id == candidate.clip_id,
                            DialogueContinuationSegmentRecord.status.in_(("CURRENT", "APPROVED")),
                        )
                    )
                    if continuation_segment is not None:
                        continuation_plan = session.get(
                            DialogueContinuationPlanRecord, continuation_segment.plan_id
                        )
                        if continuation_plan is not None:
                            from h3_studio.production.dialogue_continuation import (
                                advance_continuation_after_approval,
                                materialize_next_continuation_clip,
                            )

                            next_segment = advance_continuation_after_approval(
                                session,
                                continuation_plan,
                                segment=continuation_segment,
                                candidate_id=candidate.id,
                            )
                            if next_segment is not None:
                                materialize_next_continuation_clip(
                                    session,
                                    current_clip=candidate.clip,
                                    segment=next_segment,
                                )
                                dialogue_continuation_advanced = True
                    episode_id = approved.clip.episode_id
                    command.status = "PHASE_A_COMMITTED"
                    phase_b_retry = False
        elif action == "reject" and not phase_b_retry:
            if candidate.status.value == "REJECTED":
                phase_a_needed = False
                command.status = "PHASE_A_COMMITTED"
            elif not reason or not reason.strip():
                raise ReviewCommandError("rejection reason is required")
            if phase_a_needed:
                rejected = reject_candidate(
                    session, candidate_id, reason=reason or "", review_notes=notes
                )
                # Rejections also preserve the explicit review receipt.  In
                # particular, an automated QC rejection must be auditable
                # without implying that any proposed event was observed.
                if review_evidence is not None:
                    persist_review_evidence(session, review_evidence)
                episode_id = rejected.clip.episode_id
                command.status = "PHASE_A_COMMITTED"
                session.flush()

        phase_b_command = session.scalar(
            select(ProductionCommand).where(
                ProductionCommand.idempotency_key == phase_b_key
            )
        )
        if phase_b_command is not None and phase_b_command.status == "COMPLETE":
            stored = dict(phase_b_command.result_json or {})
            stored.setdefault("status", status_value)
            stored.setdefault("candidate_id", str(candidate_id))
            stored.setdefault("phase_b_command_id", str(phase_b_command.id))
            stored.setdefault("phase_b_status", "COMPLETE")
            stored.setdefault("candidate_status", candidate.status.value)
            stored.setdefault("clip_status", candidate.clip.status.value)
            return stored
        if phase_b_command is not None and phase_b_command.status in {
            "FAILED",
            "FAILED_RETRYABLE",
            "PHASE_B_FAILED",
        }:
            phase_b_retry = True
        if (
            execute_phase_b
            and phase_b_command is not None
            and phase_b_command.status == "RUNNING"
        ):
            # Another worker/request already owns this handoff.  Returning a
            # durable queued result is safer than submitting the same Clip a
            # second time (which can later surface as a wrong LOAD source).
            return {
                "status": status_value,
                "candidate_id": str(candidate_id),
                "phase_b_command_id": str(phase_b_command.id),
                "phase_b_status": phase_b_command.status,
                "auto_status": "RUNNING",
                "candidate_status": candidate.status.value,
                "clip_status": candidate.clip.status.value,
                "rejection_reason": candidate.rejection_reason,
            }
        if phase_b_command is None:
            # F9 Section 5: ProductionWorkItem — the worker reads this
            # explicit type instead of inferring work type from status.
            if action == "approve":
                work_item_type = (
                    "DIALOGUE_CONTINUATION_SEGMENT"
                    if dialogue_continuation_advanced
                    else "NORMAL_NEXT_CLIP"
                )
            elif retry_action is RetryAction.SPEAKER_FIX_5CTX:
                work_item_type = "SPEAKER_FIX"
            elif retry_action is RetryAction.REWRITE:
                work_item_type = "SAME_CLIP_REWRITE"
            elif retry_action is RetryAction.REROLL:
                work_item_type = "SAME_CLIP_REROLL"
            else:
                work_item_type = "SAME_CLIP_REROLL"
            phase_b_command = ProductionCommand(
                episode_id=episode_id,
                project_id=candidate.clip.episode.project_id,
                candidate_id=candidate_id,
                command_type=(
                    "ADVANCE_AFTER_APPROVAL"
                    if action == "approve"
                    else "REGENERATE_AFTER_REJECTION"
                ),
                idempotency_key=phase_b_key,
                source=source,
                payload_hash=payload_hash,
                status="RUNNING" if execute_phase_b else "PENDING",
                current_stage="PENDING",
                retryable=True,
                claimed_at=datetime.now() if execute_phase_b else None,
                heartbeat_at=datetime.now() if execute_phase_b else None,
                parent_command_id=command.id,
                target_snapshot_json={
                    "source_candidate_id": str(candidate_id),
                    "review_action": action,
                    "rejection_reason": reason if action == "reject" else None,
                    "retry_action": retry_action.value if retry_action else None,
                    "work_item_type": work_item_type,
                    "dramatic_unit_id": (
                        dict(
                            dict(
                                (candidate.execution_snapshot_json or {}).get(
                                    "beat_execution_plan"
                                )
                                or {}
                            ).get("current_scheduled_unit") or {}
                        ).get("unit_id")
                    ),
                    "previous_canonical_candidate_id": (
                        str(candidate.clip.previous_canonical_clip.canonical_candidate_id)
                        if candidate.clip.previous_canonical_clip
                        and candidate.clip.previous_canonical_clip.canonical_candidate_id
                        else None
                    ),
                    "workflow_role": dict(
                        (candidate.workflow_snapshot_json or {}).get("metadata") or {}
                    ).get("workflow_role"),
                },
                scope_snapshot_json={
                    "project_id": str(candidate.clip.episode.project_id),
                    "episode_id": str(candidate.clip.episode_id),
                    "clip_id": str(candidate.clip_id),
                    "candidate_id": str(candidate_id),
                    "beat_id": str(candidate.clip.beat_id) if candidate.clip.beat_id else None,
                },
            )
            session.add(phase_b_command)
            session.flush()
            phase_b_claimed_by_request = execute_phase_b
        elif execute_phase_b and phase_b_command.status == "PENDING":
            # Claim before commit so the background poller cannot race the
            # inline Desktop/Discord handoff and submit duplicate work.
            phase_b_command.status = "RUNNING"
            phase_b_command.claimed_at = datetime.now()
            phase_b_command.heartbeat_at = datetime.now()
            phase_b_command.retryable = True
            phase_b_claimed_by_request = True
        command.result_json = {
            **dict(command.result_json or {}),
            "phase_b_command_id": str(phase_b_command.id),
            "phase_b_status": phase_b_command.status,
            "candidate_status": candidate.status.value,
            "clip_status": candidate.clip.status.value,
            "rejection_reason": candidate.rejection_reason,
        }
        update_candidate_review_lifecycle(
            session,
            candidate,
            status_text="APPROVED" if action == "approve" else "REJECTED",
            source=source,
            body=(
                f"Clip {candidate.clip.clip_index}, Candidate {candidate.candidate_number} "
                f"{status_value}. Next production command: {phase_b_command.status}."
            ),
        )
        session.commit()

    if not execute_phase_b or not phase_b_claimed_by_request:
        return {
            "status": status_value,
            "candidate_id": str(candidate_id),
            "phase_b_command_id": str(phase_b_command.id),
            "phase_b_status": phase_b_command.status,
            "auto_status": "QUEUED" if phase_b_command.status == "PENDING" else "RUNNING",
            "candidate_status": candidate.status.value,
            "clip_status": candidate.clip.status.value,
            "rejection_reason": candidate.rejection_reason,
        }

    # LF2-R4T-F13: single-flight production-work ownership. This Phase B
    # command already won its own candidate-scoped dedup above, but a
    # DIFFERENT candidate's manual auto-prepare-next call could still be
    # racing this same Episode for the LLM/render runtime -- claim the
    # episode-level lease before ever reaching auto_produce_next, and
    # release it unconditionally afterward.
    from h3_studio.production.production_lease import (
        already_in_progress_response,
        get_active_lease,
        release_episode_production_lease,
        try_claim_episode_production_lease,
    )

    with factory() as lease_session:
        claimed = try_claim_episode_production_lease(
            lease_session,
            episode_id=episode_id,
            command_id=phase_b_command.id,
            kind="COMMAND",
        )
        if not claimed:
            lease = get_active_lease(lease_session, episode_id=episode_id)
            lease_session.commit()
            if lease is not None and lease.command_id != phase_b_command.id:
                return {
                    "status": status_value,
                    "candidate_id": str(candidate_id),
                    "phase_b_command_id": str(phase_b_command.id),
                    **already_in_progress_response(lease),
                }
        else:
            lease_session.commit()

    from h3_studio.production.continuous_production import auto_produce_next

    try:
        regeneration_direction = reason or ""
        # A rejection must preserve the validated speech mode while still
        # exposing the operator's feedback.  Passing only a short reason such
        # as "Unexpected Speech" allowed a silent regeneration to drift back
        # into vocal actions during replanning.
        if action == "reject":
            with factory() as source_session:
                source_candidate = source_session.get(Candidate, candidate_id)
                source_spec = (
                    dict(source_candidate.clip_spec_json or {})
                    if source_candidate is not None
                    else {}
                )
            if not source_spec.get("dialogue_turns") and rejection_indicates_unwanted_speech(
                regeneration_direction
            ):
                regeneration_direction = (
                    f"{regeneration_direction}\n"
                    "REGENERATION CONTRACT: preserve this Clip as SILENT. "
                    "Do not include dialogue, vocal events, breath, exhale, sigh, hum, or any "
                    "intentional character sound; keep every mouth closed. "
                    "Use environmental ambience and foley only."
                ).strip()
        # LF2-R4T-F15-G-P2.2 Part B: bounded immediate retry of ONLY this
        # narrow Phase-B continuation call -- never the human-approval
        # decision above (already committed before this try block began)
        # or candidate/canonical-promotion logic. Reuses the SAME
        # idempotency_key on every attempt, so this is safe under the
        # existing ProductionCommand.idempotency_key uniqueness /
        # Candidate.production_command_key resume-not-duplicate guarantees
        # -- a retried call resumes the same durable work, it never starts
        # a second one. Only IMMEDIATE_TRANSIENT_RETRY-classified failures
        # get an immediate retry; every other disposition re-raises
        # unchanged into the except block below, which still persists
        # FAILED_RETRYABLE exactly as before.
        from h3_studio.production.retry_disposition import (
            RetryDisposition,
            classify_retry_disposition,
        )

        immediate_retry_attempt = 0
        while True:
            # LF2-R4T-F15-G-P2.2: auto_produce_next's OWN internal state
            # check (continuous_production.py) sees this idempotency_key's
            # ProductionCommand already sitting in FAILED_RETRYABLE after a
            # first failed attempt and immediately raises "retry
            # explicitly" for any trigger other than "RETRY" -- a second
            # attempt with the ORIGINAL trigger would never even reach
            # ComfyUI submission again. Every retry attempt after the first
            # must use trigger="RETRY" to resume the same durable command.
            effective_trigger = (
                "RETRY"
                if immediate_retry_attempt > 0 or phase_b_retry
                else ("AUTO_APPROVE" if action == "approve" else "AUTO_REJECT")
            )
            try:
                next_run = await auto_produce_next(
                    request,
                    episode_id,
                    idempotency_key=phase_b_key,
                    creative_direction=regeneration_direction,
                    trigger=effective_trigger,
                    parent_candidate_id=candidate_id if action == "reject" else None,
                    retry_action=retry_action,
                )
                break
            except Exception as immediate_exc:
                immediate_retry_attempt += 1
                from h3_studio.production.continuous_production import (
                    _failure_detail as _immediate_failure_detail,
                )

                _immediate_detail_code, _, _ = _immediate_failure_detail(immediate_exc)
                immediate_code = (
                    getattr(immediate_exc, "code", None)
                    or getattr(immediate_exc, "error_code", None)
                    or (
                        _immediate_detail_code
                        if _immediate_detail_code != "AUTO_NEXT_FAILED"
                        else None
                    )
                )
                if (
                    classify_retry_disposition(immediate_code)
                    is RetryDisposition.IMMEDIATE_TRANSIENT_RETRY
                    and immediate_retry_attempt <= MAX_IMMEDIATE_TRANSIENT_RETRY_ATTEMPTS
                ):
                    continue
                raise
        result: dict[str, Any] = {
            "status": status_value,
            "candidate_id": str(candidate_id),
            "auto_run_id": str(next_run.run_id) if next_run.run_id else None,
            "auto_candidate_id": str(next_run.candidate_id) if next_run.candidate_id else None,
            "auto_status": next_run.status,
            "candidate_status": status_value.upper(),
            "clip_status": "ACCEPTED" if action == "approve" else "PROMPT_READY",
        }
        with factory() as session:
            command = session.scalar(select(ProductionCommand).where(ProductionCommand.idempotency_key == key))
            if command is not None:
                # Phase B remains durable/running until the render worker
                # reaches REVIEW_PENDING.  The review transaction itself is
                # complete, but render submission is not final completion.
                command.status = "COMPLETE"
                command.result_json = result
                command.completed_at = datetime.now()
                if action == "approve":
                    # F8 Section 5: best-effort, never blocking. A failure
                    # here is diagnostic evidence, not a Phase B failure.
                    from h3_studio.production.delivery_pipeline import (
                        apply_delivery_policy_if_needed,
                    )

                    approved_candidate = session.get(Candidate, candidate_id)
                    if approved_candidate is not None:
                        apply_delivery_policy_if_needed(session, approved_candidate, settings=settings)
                candidate = session.get(Candidate, candidate_id)
                if candidate is not None:
                    update_candidate_review_lifecycle(
                        session,
                        candidate,
                        status_text="APPROVED" if action == "approve" else "REJECTED",
                        source=source,
                        body=(
                            f"Clip {candidate.clip.clip_index}, Candidate {candidate.candidate_number} "
                            f"{status_value}. Next generation: {next_run.status}."
                        ),
                    )
                phase_b = session.scalar(
                    select(ProductionCommand).where(
                        ProductionCommand.idempotency_key == phase_b_key
                    )
                )
                if phase_b is not None and phase_b.status != "COMPLETE":
                    phase_b.status = "RUNNING"
                    # ``auto_produce_next`` has already persisted the exact
                    # submission checkpoint. Do not overwrite its newer
                    # stage/heartbeat with the legacy label here.
                    phase_b.current_stage = phase_b.current_stage or ProductionStage.RENDERING.value
                    phase_b.completed_at = None
                    phase_b.retryable = True
                    phase_b.result_json = dict(result)
                session.commit()
        return result
    except Exception as exc:
        result = {
            "status": status_value,
            "candidate_id": str(candidate_id),
            "auto_status": f"FAILED: {str(exc)[:240]}",
            "candidate_status": status_value.upper(),
            "clip_status": "ACCEPTED" if action == "approve" else "PROMPT_READY",
            "rejection_reason": candidate.rejection_reason,
        }
        with factory() as session:
            command = session.scalar(select(ProductionCommand).where(ProductionCommand.idempotency_key == key))
            if command is not None:
                command.status = "PHASE_B_FAILED"
                command.error_code = "PHASE_B_FAILED"
                command.error_message = str(exc)[:1000]
                command.retryable = True
                command.retry_strategy = "RESUME_PHASE_B"
                command.failure_evidence_json = {
                    "error_type": type(exc).__name__,
                    "error_message": str(exc)[:1000],
                }
                command.result_json = result
                candidate = session.get(Candidate, candidate_id)
                if candidate is not None:
                    update_candidate_review_lifecycle(
                        session,
                        candidate,
                        status_text="APPROVED" if action == "approve" else "REJECTED",
                        body=(
                            f"Clip {candidate.clip.clip_index}, Candidate {candidate.candidate_number} "
                            f"{status_value}. Next generation: FAILED. Reason: {str(exc)[:240]}"
                        ),
                    )
                phase_b = session.scalar(
                    select(ProductionCommand).where(
                        ProductionCommand.idempotency_key == phase_b_key
                    )
                )
                if phase_b is not None and phase_b.status != "COMPLETE":
                    phase_b.current_stage = phase_b.current_stage or ProductionStage.FAILED.value
                    # LF2-R4T-F15-G-P2.2: `auto_produce_next`'s own except
                    # block (continuous_production.py) already calls
                    # `_record_command_failure` with a code derived via
                    # `_failure_detail(exc)` BEFORE re-raising -- by the
                    # time execution reaches here, `phase_b.error_code` may
                    # already be stamped with that function's generic
                    # "AUTO_NEXT_FAILED" fallback (when `exc` has no
                    # `.detail` dict, e.g. most direct domain exceptions
                    # like ClipQualityGateError/H3PromptCompilationError,
                    # which expose `.code` instead). The prior P2 fix
                    # checked `phase_b.error_code or getattr(exc, "code")`
                    # -- that `or` chain let the already-set generic value
                    # win every time and never reached the specific `.code`
                    # extraction at all. Reuse the SAME extraction
                    # `_failure_detail` uses (HTTPException-style `.detail`
                    # dict), plus `.code`/`.error_code`, and let a freshly
                    # extracted SPECIFIC code always take priority over
                    # whatever generic fallback was already stamped.
                    from h3_studio.production.continuous_production import (
                        _failure_detail,
                    )

                    detail_error_code, _detail_message, _detail_evidence = _failure_detail(exc)
                    specific_error_code = (
                        getattr(exc, "code", None)
                        or getattr(exc, "error_code", None)
                        or (
                            detail_error_code
                            if detail_error_code != "AUTO_NEXT_FAILED"
                            else None
                        )
                    )
                    phase_b.error_code = (
                        specific_error_code
                        or phase_b.error_code
                        or "PHASE_B_FAILED"
                    )
                    phase_b.error_message = str(exc)[:4000]
                    phase_b.retryable = True
                    phase_b.retry_strategy = "RESUME_CHECKPOINT"
                    from h3_studio.production.retry_disposition import (
                        classify_retry_disposition,
                    )

                    retry_disposition = classify_retry_disposition(phase_b.error_code)
                    phase_b.failure_evidence_json = {
                        **dict(phase_b.failure_evidence_json or {}),
                        "error_type": type(exc).__name__,
                        "error_message": str(exc)[:1000],
                        # LF2-R4T-F15-G-P2: recorded but not yet acted on --
                        # the actual bounded IMMEDIATE_TRANSIENT_RETRY
                        # re-invocation is a follow-up change to this same
                        # except block once its idempotent-retry safety has
                        # been proven against a real transient failure in
                        # the isolated validation lab, not merely unit
                        # tests. Until then every disposition still falls
                        # through to the existing FAILED_RETRYABLE ->
                        # staleness-sweep path unchanged, so this is
                        # additive evidence, not a behavior change.
                        "retry_disposition": retry_disposition.value,
                    }
                    phase_b.last_transition_at = datetime.now()
                    phase_b.result_json = dict(result)
                    touch_command(
                        session,
                        phase_b,
                        stage=phase_b.current_stage,
                        status="FAILED_RETRYABLE",
                        error_code=phase_b.error_code,
                        safe_diagnostic=phase_b.error_message,
                        checkpoint={"review_phase_b": result},
                    )
                    result.update(
                        {
                            "phase_b_command_id": str(phase_b.id),
                            "phase_b_status": phase_b.status,
                            "retryable": bool(phase_b.retryable),
                            "error_code": phase_b.error_code,
                        }
                    )
                session.commit()
        return result
    finally:
        # LF2-R4T-F13: release the episode-level lease unconditionally so
        # the next caller (manual retry, Discord retry, or the next real
        # Phase B) can claim fresh.
        with factory() as release_session:
            release_episode_production_lease(
                release_session, episode_id=episode_id, command_id=phase_b_command.id
            )
            release_session.commit()
