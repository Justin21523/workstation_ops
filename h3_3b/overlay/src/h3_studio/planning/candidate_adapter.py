from __future__ import annotations

import uuid
from typing import Any

from h3_studio.domain.enums import RetryAction, SceneTransitionMode, WorkflowRole
from h3_studio.planning.continuation_timeline import build_continuation_prompt_timeline
from h3_studio.planning.creative_dialogue_director import creative_director_gate_evidence
from h3_studio.planning.h3_execution_prompt import (
    H3_CONFORMANCE_VERSION,
    H3_OFFICIAL_CLEAN_REF2VA_V1,
    H3_OFFICIAL_SOURCE_REVISION,
    H3_RENDERER_VERSION,
    H3PromptCompilationError,
    project_h3_execution_prompt,
    project_silent_ending,
)
from h3_studio.planning.h3_prompt_contract_audit import build_h3_prompt_contract_audit
from h3_studio.planning.h3_prompt_semantic_coverage import (
    CoverageStage,
    evaluate_h3_prompt_semantic_coverage,
)
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
)
from h3_studio.planning.prompt_master import PromptMaster
from h3_studio.planning.prompt_validator import validate_complete_prompt
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.candidate_generation import CandidateGenerationRequest
from h3_studio.production.ending_state import (
    EndingStateProvenance,
    build_segment_expected_ending_state,
    ensure_planned_ending_state,
    resolve_continuation_ending_projection,
)
from h3_studio.production.prompt_compilation import PromptCompilerInvariantFailed
from h3_studio.production.quality_contracts import evaluate_speech_operating_point
from h3_studio.production.speaker_binding import (
    SpeakerPromptPlan,
    resolve_effective_speaker_audio_tags,
    select_speaker_aware_references,
)
from h3_studio.planning.h3_prompt_v3.budget import COMPILER_OWNS_TIMING
from h3_studio.production.speech_contract import (
    build_dialogue_timing_budget,
    execution_audio_summary,
)
from h3_studio.production.voice_authority import materialize_picture_authority
from h3_studio.story.packet import filter_environment_authority
from h3_studio.story.speech_authority import resolved_speech_requirement_from_payload
from h3_studio.workflows.injector import ReferenceInjection


def _previous_ending_source_provenance(raw: dict[str, Any]) -> EndingStateProvenance:
    """A bare approval ("MATCHES_PLANNED") does not prove every field was
    human-observed -- only an explicit human edit does. See
    ``production/ending_state.py::EndingStateProvenance``."""

    confirmation_mode = str(raw.get("confirmation_mode") or "")
    if confirmation_mode == "HUMAN_EDITED":
        return EndingStateProvenance.HUMAN_CONFIRMED
    return EndingStateProvenance.PLANNED


def _previous_ending_for_execution(
    packet: StoryPacket | None,
    spec: ClipSpec,
) -> dict[str, Any]:
    """Return the approved predecessor in the mode-appropriate safe shape.

    LF2-R4T-F15-G: before projecting, the raw actual-ending snapshot is run
    through ``resolve_continuation_ending_projection`` so an internally
    contradictory historical row (e.g. "mouths closed" next to an active
    speaker with an open mouth, as in Clip 12's stored evidence) never
    passes both contradictory facts downstream -- the disputed authority is
    marked unknown/omitted instead of guessed. The stored row itself is
    never rewritten; only this runtime projection is normalized.
    """

    raw = packet.previous_actual_ending_state if packet else None
    if not raw:
        return {}
    previous_boundary = raw.get("speaker_boundary") if isinstance(raw, dict) else None
    previous_had_speech = bool(
        isinstance(previous_boundary, dict)
        and (
            previous_boundary.get("last_speaker")
            or previous_boundary.get("active_speaker_at_boundary")
        )
    )
    normalized, _provenance = resolve_continuation_ending_projection(
        dict(raw),
        speech_mode="DIALOGUE" if previous_had_speech else "SILENT",
        source_provenance=_previous_ending_source_provenance(raw),
    )
    if spec.is_silent:
        projected = project_silent_ending(filter_environment_authority(normalized))
        if isinstance(projected, dict):
            # Evidence is backend authority for the production contract, not
            # creative continuity prose.  Keep it available to the contract
            # after the model-facing silent projection strips provenance keys;
            # the execution-prompt formatter independently denies these keys.
            evidence = normalized.get("evidence")
            if isinstance(evidence, dict) and evidence:
                projected = {**projected, "evidence": dict(evidence)}
            return dict(projected)
        return {}
    return filter_environment_authority(normalized)


def _rederive_planned_ending_for_current_segment(
    spec: ClipSpec, *, is_final_segment: bool
) -> ClipSpec:
    """Re-derive the CURRENT (first) production segment's own planned
    ending after ``spec.dialogue_turns`` has been projected down to just
    that segment.

    LF2-R4T-F15-G section 13: per-segment ending state (first/last speaker,
    active-speaker-at-boundary, mouth closure) must be derived from THIS
    segment's own content, not copied from a stale full-proposal
    ``planned_ending_state`` computed before the D1/Arc split projected
    ``dialogue_turns`` down to only the first segment. Only the
    speaker/mouth-specific fields are replaced; environment/camera/story
    continuity fields are untouched.
    """
    from h3_studio.planning.schemas import PlannedEndingState

    turns_payload = tuple(
        {"speaker_key": turn.speaker_key, "text": turn.text} for turn in spec.dialogue_turns
    )
    segment_ending = build_segment_expected_ending_state(
        turns_payload, is_final_segment=is_final_segment, bindings=spec.bindings
    )
    existing = (
        spec.planned_ending_state.model_dump(mode="json")
        if spec.planned_ending_state is not None
        else {}
    )
    merged = {
        **existing,
        "description": segment_ending["description"],
        "character_states": segment_ending["character_states"],
        "speaker_boundary": segment_ending["speaker_boundary"],
    }
    return spec.model_copy(
        update={"planned_ending_state": PlannedEndingState.model_validate(merged)}
    )


async def build_candidate_generation_request(
    *,
    clip_id: uuid.UUID,
    workflow_profile_id: uuid.UUID,
    spec: ClipSpec,
    seed: int,
    output_prefix: str,
    latent_prefix: str,
    references: tuple[ReferenceInjection, ...],
    video_context: int | None = None,
    audio_context: int | None = None,
    ref_image_size: str | None = None,
    workflow_set_key: str | None = None,
    workflow_role: WorkflowRole | None = None,
    reference_preset_id: uuid.UUID | None = None,
    parent_candidate_id: uuid.UUID | None = None,
    retry_action: RetryAction | None = None,
    manual_override_json: dict[str, Any] | None = None,
    creative_context_provenance: dict[str, str] | None = None,
    packet: StoryPacket | None = None,
    quality_report: dict[str, Any] | None = None,
    repair_history: list[dict[str, Any]] | None = None,
    production_command_key: str | None = None,
    dialogue_continuation_plan: dict[str, Any] | None = None,
    dialogue_arc_plan: dict[str, Any] | None = None,
    prompt_profile: str = H3_OFFICIAL_CLEAN_REF2VA_V1,
    v3_composer: object | None = None,
    v3_composer_policy_text: str | None = None,
    scene_transition_mode: SceneTransitionMode | None = None,
) -> CandidateGenerationRequest:
    """Compose validated ClipSpec data into the existing generation boundary."""
    from h3_studio.planning.quality_gate import (
        ClipQualityGateError,
        validate_clip_quality,
    )

    # SPEAKER_FIX is a CONTINUE workflow with a different audio context; every
    # prompt-semantic consumer (execution prompt, V3 task_role, contract recompile)
    # keys on "CONTINUE". The SPEAKER_FIX identity stays on the request itself and
    # in retry_action.
    prompt_role = (
        WorkflowRole.CONTINUE.value
        if workflow_role is WorkflowRole.SPEAKER_FIX
        else (workflow_role.value if workflow_role else None)
    )

    frozen_continuation_segment = bool(getattr(spec, "_frozen_continuation_segment", False))
    try:
        # The LLM may propose a Subject, but only the locked preset can assign
        # its concrete Picture slot.  Materialize this before any prompt is
        # formatted so the snapshot and execution prompt cannot diverge.
        spec = materialize_picture_authority(spec, references)
    except ValueError as exc:
        from h3_studio.planning.quality_gate import ClipQualityGateError

        raise ClipQualityGateError(str(exc)) from exc

    spec = ensure_planned_ending_state(spec, packet)

    if packet is not None and packet.scene_transition_authority is not None:
        if (
            scene_transition_mode is not None
            and scene_transition_mode != packet.scene_transition_authority
        ):
            raise ClipQualityGateError(
                f"SCENE_TRANSITION_AUTHORITY_CONFLICT: requested {scene_transition_mode} "
                f"does not match story packet authority {packet.scene_transition_authority}"
            )
        scene_transition_mode = packet.scene_transition_authority

    if manual_override_json and "scene_transition_mode" in manual_override_json:
        override_val = manual_override_json["scene_transition_mode"]
        if packet is not None and packet.scene_transition_authority is not None:
            packet_val = (
                packet.scene_transition_authority.value
                if hasattr(packet.scene_transition_authority, "value")
                else str(packet.scene_transition_authority)
            )
            override_str = override_val.value if hasattr(override_val, "value") else str(override_val)
            if override_str != packet_val:
                raise ClipQualityGateError(
                    f"SCENE_TRANSITION_AUTHORITY_CONFLICT: manual override {override_val} "
                    f"cannot rewrite story packet authority {packet.scene_transition_authority}"
                )
    continuation_plan = dialogue_continuation_plan or getattr(spec, "_dialogue_split_plan", None)
    if isinstance(continuation_plan, dict):
        from h3_studio.production.speech_contract import DialogueSplitPlan, segment_as_dialogue_turn

        split = DialogueSplitPlan.model_validate(continuation_plan)
        first = split.segments[0]
        from h3_studio.production.speaker_binding import DialogueTurn

        # LF2-R4T-F13 real-production finding (Clip 12, live Luca episode):
        # segment_as_dialogue_turn() intentionally includes continuation
        # tracking metadata (continuation_id/segment_index/segment_count/
        # is_final) in its returned dict, but DialogueTurn (extra="forbid")
        # has no fields for them -- the full continuation plan is already
        # preserved separately via spec._dialogue_split_plan above, so
        # project down to DialogueTurn's own fields before validating.
        turn_payload = segment_as_dialogue_turn(first)
        first_turn = DialogueTurn.model_validate(
            {key: value for key, value in turn_payload.items() if key in DialogueTurn.model_fields}
        )
        spec = spec.model_copy(
            update={
                "dialogue_turns": (first_turn,),
                "first_speaker": first.speaker_key,
                "last_speaker": first.speaker_key,
                "silent_head_seconds": 0.0,
                "silent_tail_seconds": 0.70 if not first.is_final else spec.silent_tail_seconds,
            }
        )
        spec = _rederive_planned_ending_for_current_segment(spec, is_final_segment=first.is_final)
    arc_plan_json = (
        dialogue_arc_plan or getattr(spec, "_dialogue_arc_plan", None)
        if continuation_plan is None
        else None
    )
    if isinstance(arc_plan_json, dict):
        # LF2-R4T-F14-D2: segment 1's turns come from the SAME single
        # creative arc-planning call, projected down to this Clip's
        # dialogue_turns exactly like D1 projects its first split segment
        # above -- the full arc (all segments' rich content) is preserved
        # separately via spec._dialogue_arc_plan and materialized by
        # materialize_dialogue_arc below.
        from h3_studio.production.dialogue_arc import DialogueArcPlan
        from h3_studio.production.speaker_binding import DialogueTurn

        arc = DialogueArcPlan.model_validate(arc_plan_json)
        first_segment = arc.segments[0]
        first_turns = tuple(
            DialogueTurn(
                order=index,
                speaker_key=turn.speaker_key,
                text=turn.text,
                speech_rate=turn.speech_rate,
                subtext=turn.subtext,
                performance_intent=turn.performance_intent,
                listener_behavior=turn.listener_reaction_expectation,
                relationship_delta_target=first_segment.relationship_delta_target,
                utterance_state=turn.utterance_state,
                interrupts_turn_order=turn.interrupts_turn_order,
                boundary_hint=turn.boundary_hint,
            )
            for index, turn in enumerate(first_segment.turns, 1)
        )
        spec = spec.model_copy(
            update={
                "dialogue_turns": first_turns,
                "first_speaker": first_turns[0].speaker_key,
                "last_speaker": first_turns[-1].speaker_key,
                "silent_head_seconds": 0.0,
                "silent_tail_seconds": (
                    0.70 if not first_segment.is_final else spec.silent_tail_seconds
                ),
            }
        )
        spec = _rederive_planned_ending_for_current_segment(
            spec, is_final_segment=first_segment.is_final
        )
    # The structured contract is backend-derived. A model-provided
    # speech_contract is evidence at most and may not override this decision.
    from h3_studio.production.speech_contract import SpeechContract

    derived_speech_contract = SpeechContract.from_clip_spec(spec)
    spec = spec.model_copy(update={"speech_contract": derived_speech_contract})
    speech_summary = execution_audio_summary(spec)
    if speech_summary["validation_errors"]:
        raise ClipQualityGateError("; ".join(speech_summary["validation_errors"]))
    effective_footage = None
    if packet is not None:
        raw_effective = (packet.speech_production_envelope or {}).get("effective_new_footage_sec")
        if isinstance(raw_effective, (int, float)) and raw_effective > 0:
            effective_footage = float(raw_effective)
    final_report = validate_clip_quality(spec, packet, effective_new_footage_sec=effective_footage)
    if not final_report.passed:
        blocking = [
            issue
            for stage in final_report.stages.values()
            if stage.status == "BLOCKING"
            for issue in stage.issues
        ]
        raise ClipQualityGateError("; ".join(blocking))

    # The planner normally evaluates this before returning a frozen ClipSpec,
    # but this adapter is also a real producer boundary for preview/override
    # paths. Re-evaluate here so an unqualified speech operating point cannot
    # reach prompt compilation or Candidate staging through another caller.
    # A continuation segment is already immutable dialogue authority created
    # by the planner. It must be rendered or explicitly replanned as a whole;
    # this pre-freeze density gate applies only to newly authored targets.
    if (
        effective_footage is not None
        and not isinstance(continuation_plan, dict)
        and not frozen_continuation_segment
        and not COMPILER_OWNS_TIMING.get()
    ):
        operating_point = evaluate_speech_operating_point(
            spec,
            timing_budget=build_dialogue_timing_budget(
                spec, effective_new_footage_sec=effective_footage
            ),
        )
        if operating_point.decision in {"REPLAN_REQUIRED", "QUALIFICATION_ONLY"}:
            raise ClipQualityGateError(
                f"{operating_point.reason_code}: speech operating point is "
                f"{operating_point.decision.lower()} for production"
            )
    else:
        operating_point = None

    if quality_report is None:
        report_obj = validate_clip_quality(
            spec, packet, effective_new_footage_sec=effective_footage
        )
        if not report_obj.passed:
            blocking_issues: list[str] = []
            for _stage_name, stage in report_obj.stages.items():
                if stage.status == "BLOCKING":
                    blocking_issues.extend(stage.issues)
            raise ClipQualityGateError("; ".join(blocking_issues))

        serialized_stages = {}
        for stage_name, stage in report_obj.stages.items():
            serialized_stages[stage_name] = {
                "status": stage.status,
                "issues": list(stage.issues),
            }
        quality_report = {
            "passed": report_obj.passed,
            "stages": serialized_stages,
            "warnings": list(report_obj.warnings),
            "risk_scores": dict(report_obj.risk_scores),
            "dialogue_timing_budget": (
                build_dialogue_timing_budget(
                    spec,
                    effective_new_footage_sec=effective_footage,
                ).model_dump(mode="json")
                if effective_footage is not None
                else {}
            ),
        }
    else:
        quality_report = dict(quality_report)
        stages = dict(quality_report.get("stages", {}))
        for stage_name, stage in final_report.stages.items():
            stages[stage_name] = {
                "status": stage.status,
                "issues": list(stage.issues),
            }
        quality_report["stages"] = stages

    if operating_point is not None:
        quality_report["speech_operating_point"] = operating_point.model_dump(mode="json")

    plan = SpeakerPromptPlan(
        bindings=spec.bindings,
        present_subject_keys=spec.present_subject_keys,
        dialogue_turns=spec.dialogue_turns,
        style=spec.style,
        continuity=spec.continuity,
        story_intent=f"PURPOSE:\n{spec.purpose}\n\n{spec.story_intent}",
        camera=spec.camera,
        actions=spec.actions,
        audio=spec.audio,
        ending_state=spec.ending_state,
        auxiliary_audio_slots=spec.auxiliary_audio_slots,
        allowed_video_audio_slots=spec.allowed_video_audio_slots,
    )
    selected_references = select_speaker_aware_references(references, plan)
    audio_tags = resolve_effective_speaker_audio_tags(selected_references, plan)

    pm_result = PromptMaster().format_to_result(
        spec,
        speaker_audio_tags=audio_tags,
        environment_authority=filter_environment_authority(
            packet.previous_actual_ending_state if packet else None
        ),
        # current_temporal_authority has a different shape (time_of_day/
        # lighting_phase/location/... from story/temporal.py) than
        # previous_actual_ending_state -- the ending-state whitelist does
        # not apply here and would strip legitimate temporal data.
        current_temporal_authority=(packet.current_temporal_authority if packet else None),
        picture_authority_required=True,
        workflow_role=prompt_role,
    )
    prompt = pm_result.final_prompt
    validate_complete_prompt(prompt)
    try:
        PromptMaster.validate_dialogue_parity(spec, prompt)
    except ValueError as exc:
        raise ClipQualityGateError("PROMPT_DIALOGUE_PARITY_FAILED") from exc
    from h3_studio.planning.quality_gate import validate_execution_prompt_temporal_leak

    prompt_temporal_errors = validate_execution_prompt_temporal_leak(prompt, packet)
    if prompt_temporal_errors:
        raise ClipQualityGateError("; ".join(prompt_temporal_errors))

    # PromptMaster is the internal semantic evidence document.  H3 receives
    # only the deterministic official-format projection, with inactive voice
    # authority removed and each exact dialogue line represented once.
    runtime_geometry = dict(
        (packet.episode_runtime_plan if packet else {}).get("runtime_geometry") or {}
    )
    fps = float(runtime_geometry.get("fps") or 24.0)
    context_frames = int(video_context or 22)
    timeline = None
    if workflow_role is not WorkflowRole.START and effective_footage is not None:
        timeline = build_continuation_prompt_timeline(
            fps=fps,
            context_frames=context_frames,
            effective_new_footage_sec=effective_footage,
            silent_head_sec=float(spec.silent_head_seconds),
        )
    execution_kwargs: dict[str, Any] = {
        "speaker_audio_tags": audio_tags,
        # current_temporal_authority (time_of_day/lighting_phase/location/...)
        # is not shaped like previous_actual_ending_state -- do not apply the
        # ending-state whitelist here, it would strip legitimate data.
        "environment_authority": (packet.current_temporal_authority if packet else None),
        # Narrative order remains in StoryPacket history, but a fresh scene
        # must not receive previous pose/camera/blocking as generation state.
        "previous_approved_ending": (
            None
            if packet and packet.scene_transition_authority is SceneTransitionMode.NEW_SCENE_REESTABLISH
            else (_previous_ending_for_execution(packet, spec) or None)
        ),
        "workflow_role": prompt_role,
        "sampled_duration_sec": timeline.sampled_duration_sec if timeline else None,
        "trimmed_context_sec": timeline.trimmed_context_sec if timeline else None,
        "effective_new_footage_sec": effective_footage,
        "speech_requirement": (
            resolved_speech_requirement_from_payload(packet.speech_requirement).value
            if packet
            else "OPTIONAL"
        ),
        "prompt_profile": prompt_profile,
    }
    compile_attempts = 1
    compile_nondeterminism_warning: str | None = None
    if prompt_profile == H3_TIMELINE_FIRST_HYBRID_REF2VA_V3:
        # H3 MODEL-FACING PROMPT ARCHITECTURE HARDENING (2026-09), timeline-first
        # hybrid Composer: purely additive, explicit opt-in via prompt_profile --
        # V1/V2's project_h3_execution_prompt path above/below is untouched for
        # every other profile. The Composer is invoked at most ONCE here (inside
        # compose_v3_execution_prompt), never a second "determinism proof" retry
        # like V1/V2's block above -- that pattern assumes a pure function of its
        # arguments, which composition (stochastic) is not; a second Composer
        # call would violate the "compose exactly once, inside the trusted
        # boundary" invariant T2-H0A's split verification relies on (see
        # prompt_composition_v3.verify_v3_prompt_origin's docstring).
        from h3_studio.planning.prompt_composition_v3 import (
            DraftValidationError,
            TemporalPerformanceReplanRequired,
            adapt_v3_result_to_h3_execution_prompt_result,
            compose_v3_execution_prompt,
        )
        from h3_studio.production.speech_contract import LongDialogueReplanRequired

        if v3_composer is None or v3_composer_policy_text is None:
            raise ClipQualityGateError(
                "V3_COMPOSER_NOT_SUPPLIED: prompt_profile="
                f"{H3_TIMELINE_FIRST_HYBRID_REF2VA_V3!r} requires an explicit "
                "v3_composer + v3_composer_policy_text -- this profile is never "
                "silently default-composed (no hidden Qwen dependency, no "
                "accidental fake-composer-in-production)."
            )
        if effective_footage is None:
            # Real bug found and fixed this pass: this branch previously
            # substituted `effective_footage or 0.0` here, so a Clip with no
            # resolvable packet/geometry silently fed a ZERO-second speech
            # budget into V3's timing authority -- guaranteed to look
            # "over budget" for any real dialogue once that budget is
            # actually checked (see the LongDialogueReplanRequired handler
            # below), for a reason that has nothing to do with the
            # dialogue's real length. Fail closed with a clear cause
            # instead of a confusing downstream replan.
            raise ClipQualityGateError(
                "V3_EFFECTIVE_FOOTAGE_UNRESOLVED: prompt_profile="
                f"{H3_TIMELINE_FIRST_HYBRID_REF2VA_V3!r} requires a real "
                "resolved effective_new_footage_sec (from the Clip's workflow "
                "packet/geometry) -- it is never silently defaulted to 0.0."
            )
        character_key_by_speaker = {
            binding.speaker_key: f"CHARACTER_{index + 1}"
            for index, binding in enumerate(sorted(spec.bindings, key=lambda b: b.subject_index))
        }
        try:
            v3_result = await compose_v3_execution_prompt(
                spec,
                composer=v3_composer,  # type: ignore[arg-type]
                composer_policy_text=v3_composer_policy_text,
                effective_new_footage_sec=effective_footage,
                character_key_by_speaker=character_key_by_speaker,
                speaker_audio_tags=audio_tags,
                task_role=(
                    "CONTINUE"
                    if workflow_role is not None and workflow_role.value == "CONTINUE"
                    else "START"
                ),
                scene_transition_mode=(
                    packet.scene_transition_authority if packet is not None else None
                ),
            )
        except TemporalPerformanceReplanRequired as exc:
            raise ClipQualityGateError(
                f"V3_TEMPORAL_PERFORMANCE_REPLAN_REQUIRED: {exc.coverage.reason}"
            ) from exc
        except LongDialogueReplanRequired as exc:
            raise ClipQualityGateError(
                f"V3_LONG_DIALOGUE_REPLAN_REQUIRED: {exc.reason}"
            ) from exc
        except DraftValidationError as exc:
            raise ClipQualityGateError(
                "V3_PROMPT_COMPOSITION_FAILED: " + "; ".join(exc.errors)
            ) from exc
        except ValueError as exc:
            # Fail-closed projector/invariant errors -- e.g.
            # V3_SILENT_CLIP_UNEXPECTED_VOICE_REFERENCE (a NO_DIALOGUE
            # ClipSpec carrying a Character voice Audio reference, per plan
            # directive "V3 PRODUCTION ENGINE COMPLETENESS CLOSURE" Sec. 4
            # case D) or a missing character_key_by_speaker entry in the
            # SPEECH-mode projector. NO_DIALOGUE Clips (zero dialogue_turns,
            # zero intentional_vocal_events) are now a first-class V3 shape
            # via project_temporal_performance_plan_for_silent_clip_spec; a
            # Clip with nonverbal vocal events but no lexical dialogue
            # remains an honestly-scoped gap -- V1/V2's existing SILENT-mode
            # path remains the real path for that case, unaffected by this
            # branch.
            raise ClipQualityGateError(f"V3_PROJECTOR_ERROR: {exc}") from exc
        execution_result = adapt_v3_result_to_h3_execution_prompt_result(spec, v3_result)
        # Persisted server-side (never caller-suppliable) into the same
        # execution_snapshot_json boundary V1/V2's h3_execution_prompt_sha256
        # already uses -- this IS the T2-H0A frozen-draft trust anchor for V3
        # (see prompt_composition_v3.verify_v3_prompt_origin's docstring).
        quality_report["v3_frozen_composition"] = v3_result.frozen.model_dump(mode="json")
    else:
        try:
            execution_result = project_h3_execution_prompt(spec, **execution_kwargs)
        except H3PromptCompilationError as first_exc:
            # Deterministic re-attempt with identical inputs. project_h3_execution_prompt
            # is a pure function of its arguments, so this is not "retry with
            # variation" — it is a determinism proof before declaring the failure
            # terminal. It must never trigger another LLM planning call.
            compile_attempts = 2
            try:
                execution_result = project_h3_execution_prompt(spec, **execution_kwargs)
            except H3PromptCompilationError as second_exc:
                raise PromptCompilerInvariantFailed(
                    "PROMPT_COMPILER_INVARIANT_FAILED",
                    "SYSTEM_BLOCKED: deterministic H3 prompt compilation failed twice "
                    f"for the same validated ClipSpec (proposal_sha256="
                    f"{getattr(spec, 'proposal_sha256', None)}): {second_exc}",
                    attempt=2,
                ) from second_exc
            compile_nondeterminism_warning = (
                f"H3 prompt compilation failed on attempt 1 ({first_exc.code}) but "
                "succeeded deterministically on attempt 2 - investigate non-determinism "
                "in project_h3_execution_prompt inputs"
            )
    execution_prompt = execution_result.text
    prompt_temporal_errors = validate_execution_prompt_temporal_leak(execution_prompt, packet)
    if prompt_temporal_errors:
        raise ClipQualityGateError("; ".join(prompt_temporal_errors))
    quality_report.setdefault("stages", {})["EXECUTION_TEMPORAL_PROMPT"] = {
        "status": "PASS",
        "issues": [],
    }
    quality_report.setdefault("stages", {})["PROMPT_DIALOGUE_PARITY"] = {
        "status": "PASS",
        "issues": [],
    }
    quality_report["h3_execution_prompt_compile_attempts"] = compile_attempts
    if compile_nondeterminism_warning:
        quality_report.setdefault("warnings", [])
        if compile_nondeterminism_warning not in quality_report["warnings"]:
            quality_report["warnings"] = [
                *quality_report["warnings"],
                compile_nondeterminism_warning,
            ]
    quality_report["prompt_master_sha256"] = pm_result.prompt_sha256
    quality_report["h3_execution_prompt_sha256"] = execution_result.sha256
    quality_report["h3_execution_prompt"] = execution_result.model_dump(mode="json")
    # T2-H0A: additive evidence so production/contract.py's submission-time
    # gate can recompile this exact prompt server-side from the same typed
    # kwargs used here, without reconstructing them from a caller-supplied
    # H3ExecutionPromptResult (which would not close the shadow-prompt
    # origin-bypass gap -- see contract.py's H3_PROMPT_CONTRACT_AUDIT check).
    quality_report["speech_requirement"] = execution_kwargs.get("speech_requirement", "OPTIONAL")
    # H3 MODEL-FACING PROMPT ARCHITECTURE HARDENING (2026-09): persist the
    # actual serializer-content profile used so contract.py's H0A
    # server-recompile gate recomputes with the SAME profile -- recompiling
    # a V2-produced Candidate with the V1 default would create a false
    # parity mismatch, not a real origin-bypass detection.
    quality_report["prompt_profile"] = execution_kwargs.get(
        "prompt_profile", H3_OFFICIAL_CLEAN_REF2VA_V1
    )
    quality_report["effective_new_footage_sec"] = execution_kwargs.get("effective_new_footage_sec")
    quality_report["continuation_prompt_timeline"] = (
        timeline.model_dump(mode="json") if timeline is not None else None
    )
    silent_execution_profile = (
        {
            "mode": "SILENT",
            "speech_contract": "SILENT",
            "active_speakers": [],
            "active_audio_slots": [],
            "voice_reference_activation": "NONE",
            "visual_reference_activation": "PICTURE_ONLY",
            "previous_ending_projection": "PHYSICAL_ENVIRONMENT_ONLY",
        }
        if spec.is_silent
        else None
    )
    # LF2-R4T-F14-G: deterministic semantic-coverage evidence, additive to
    # (never a replacement for) the structural checks above. WARN-only
    # visibility in this batch -- promoting a REQUIRED_MISSING or
    # REQUIRED_AUTHORITATIVE_SEMANTIC_WITH_NO_APPROVED_PROJECTION finding to
    # a hard BLOCK is an explicit follow-up decision (see
    # docs/LF2-R4T-F14-G-ACCEPTANCE-REPORT.md), not enabled silently here --
    # a first-run auditor should not be able to halt live production before
    # a burn-in period confirms zero false positives against real Luca data.
    coverage_report = evaluate_h3_prompt_semantic_coverage(
        spec,
        execution_result,
        clip_id=str(clip_id),
        coverage_stage=CoverageStage.PRE_BIND,
        workflow_role=prompt_role,
        environment_authority=execution_kwargs.get("environment_authority"),
        actual_ending_authority={
            "state": _previous_ending_for_execution(packet, spec),
            "source": "APPROVED_CANONICAL"
            if packet and packet.previous_actual_ending_state
            else "START",
        },
        quality_gate_report=quality_report,
    )
    quality_report["h3_prompt_semantic_coverage"] = coverage_report.semantic_dump()
    quality_report["h3_prompt_semantic_coverage_pre_bind"] = coverage_report.semantic_dump()

    # LF2-R4T-F15-G-P2: computed here (not in production/contract.py) because
    # the real ReferenceInjection objects/audio_tags this needs are only
    # alive at this call site -- contract.py's H3_PROMPT_SEMANTIC_COVERAGE
    # gate re-derives its own inputs from serialized evidence dicts, but that
    # reconstruction cost is not worth paying twice for the same audit.
    # final_comfy_h3_prompt_sha256 is intentionally None here: the real
    # ComfyUI-graph readback only exists after WorkflowInjector.build() runs
    # (candidate_generation.py), so prompt_parity is "PENDING" at this
    # pre-submission point and is authoritative only once contract.py's
    # strict_evidence gate re-checks it against runtime_workflow's
    # comfyui_effective_prompt_sha256.
    prompt_contract_audit = build_h3_prompt_contract_audit(
        spec,
        execution_result,
        speech_requirement=execution_kwargs.get("speech_requirement", "OPTIONAL"),
        selected_references=selected_references,
        speaker_audio_tags=audio_tags,
    )
    quality_report["h3_prompt_contract_audit"] = prompt_contract_audit.model_dump(mode="json")

    return CandidateGenerationRequest(
        clip_id=clip_id,
        workflow_profile_id=workflow_profile_id,
        prompt=execution_prompt,
        seed=seed,
        output_prefix=output_prefix,
        latent_prefix=latent_prefix,
        references=selected_references,
        video_context=video_context,
        audio_context=audio_context,
        ref_image_size=ref_image_size,
        workflow_set_key=workflow_set_key,
        workflow_role=workflow_role,
        reference_preset_id=reference_preset_id,
        parent_candidate_id=parent_candidate_id,
        retry_action=retry_action,
        scene_transition_mode=scene_transition_mode,
        clip_spec_json=spec.model_dump(mode="json"),
        prompt_master_version=PromptMaster.version,
        manual_override_json=dict(manual_override_json or {}),
        quality_gate_json={
            "passed": quality_report.get("passed", True),
            "plan_compile_pass": getattr(spec, "_plan_compile_pass", True),
            "stages": quality_report.get("stages", {}),
            "warnings": list(quality_report.get("warnings", [])),
            "risk_scores": dict(quality_report.get("risk_scores", {})),
            # ``prompt_sha256`` is the exact model-facing prompt hash used by
            # the injector.  Keep PromptMaster's semantic hash separately.
            "prompt_sha256": execution_result.sha256,
            "prompt_master_sha256": pm_result.prompt_sha256,
            "h3_execution_prompt_sha256": execution_result.sha256,
            "h3_execution_prompt": execution_result.model_dump(mode="json"),
            "h3_execution_prompt_compile_attempts": quality_report.get(
                "h3_execution_prompt_compile_attempts", 1
            ),
            "h3_prompt_semantic_coverage": quality_report.get("h3_prompt_semantic_coverage"),
            "h3_prompt_contract_audit": quality_report.get("h3_prompt_contract_audit"),
            "h3_prompt_provenance": {
                "h3_prompt_mode": execution_result.mode,
                "official_prompt_spec_version": execution_result.version,
                "official_source_revision": H3_OFFICIAL_SOURCE_REVISION,
                "renderer_version": H3_RENDERER_VERSION,
                "conformance_version": H3_CONFORMANCE_VERSION,
            },
            "dialogue_sha256": pm_result.dialogue_sha256,
            "prompt_blocks": [b.model_dump(mode="json") for b in pm_result.blocks],
            "speaker_audio_tags": dict(audio_tags),
            # T2-H0A: additive, needed by production/contract.py to
            # deterministically recompile this exact prompt server-side.
            # (`continuation_prompt_timeline` is already persisted a few
            # keys below in this same dict -- reused as-is, not duplicated.)
            "speech_requirement": quality_report.get("speech_requirement", "OPTIONAL"),
            "effective_new_footage_sec": quality_report.get("effective_new_footage_sec"),
            # H3 MODEL-FACING PROMPT ARCHITECTURE HARDENING (2026-09): this
            # key was being SET on quality_report but never copied into this
            # whitelist dict -- request.quality_gate_json (what contract.py's
            # H0A gate actually reads) always fell back to the V1 default,
            # so a real V2 Candidate's server-recompile always recompiled as
            # V1 and produced a false SHADOW_ORIGIN parity mismatch.
            "prompt_profile": quality_report.get("prompt_profile", H3_OFFICIAL_CLEAN_REF2VA_V1),
            # H3 HYBRID PROMPT COMPOSER V3 (2026-09): same allowlist-copy
            # requirement as prompt_profile above -- this IS the T2-H0A
            # frozen-draft trust anchor (production/contract.py's V3 branch
            # reads it back from quality_gate_json, never from a caller-
            # suppliable request field). None for V1/V2 requests.
            "v3_frozen_composition": quality_report.get("v3_frozen_composition"),
            "scene_transition_mode": (
                scene_transition_mode.value
                if hasattr(scene_transition_mode, "value")
                else str(scene_transition_mode)
            )
            if scene_transition_mode
            else None,
            "audio_contract": {
                "mode": "SILENT" if spec.is_silent else "DIALOGUE",
                "active_speakers": list(plan.active_speaker_keys),
                "active_audio_slot_indexes": list(plan.active_audio_slot_indexes),
                "primary_voice_slots": {
                    binding.speaker_key: binding.primary_voice_slot for binding in plan.bindings
                },
                "intentional_vocal_events": list(spec.intentional_vocal_events),
                "video_context": video_context,
                "audio_context": audio_context,
                "structured": speech_summary,
            },
            "silent_execution_profile": silent_execution_profile,
            "temporal_authority": (dict(packet.current_temporal_authority) if packet else {}),
            "scene_transition_authority": (
                packet.scene_transition_authority if packet else "SAME_SCENE_CONTINUATION"
            ),
            "future_lighting_arc": dict(packet.future_lighting_arc) if packet else {},
            "temporal_transition_authorized": bool(
                packet.clip_planning_envelope.get("temporal_transition_authorized", False)
            )
            if packet
            else False,
            "provenance": dict(creative_context_provenance or {}),
            "story_packet": packet.model_dump(mode="json") if packet else None,
            "pacing": dict(packet.pacing) if packet else {},
            "beat_execution_plan": dict(packet.beat_execution_plan) if packet else {},
            "clip_planning_envelope": dict(packet.clip_planning_envelope) if packet else {},
            "episode_runtime_plan": dict(packet.episode_runtime_plan) if packet else {},
            "dialogue_timing_budget": dict(quality_report.get("dialogue_timing_budget") or {}),
            "continuation_prompt_timeline": (
                timeline.model_dump(mode="json") if timeline is not None else None
            ),
            "repair_history": repair_history or [],
        },
        production_command_key=production_command_key,
        dialogue_continuation_plan_json=continuation_plan,
        dialogue_arc_plan_json=arc_plan_json if isinstance(arc_plan_json, dict) else None,
        production_contract_json={
            "scope": {
                "project_id": None,
                "episode_id": None,
                "clip_id": str(clip_id),
                "act_id": packet.current_act.get("id") if packet and packet.current_act else None,
                "scene_id": packet.current_scene.get("id")
                if packet and packet.current_scene
                else None,
                "beat_id": packet.current_beat.get("id")
                if packet and packet.current_beat
                else None,
                "workflow_role": prompt_role,
            },
            "story_authority": {
                **(dict(packet.story_authority) if packet else {}),
                "valid": bool(
                    packet and packet.current_act and packet.current_scene and packet.current_beat
                ),
                "act_id": packet.current_act.get("id") if packet and packet.current_act else None,
                "scene_id": packet.current_scene.get("id")
                if packet and packet.current_scene
                else None,
                "beat_id": packet.current_beat.get("id")
                if packet and packet.current_beat
                else None,
                "scene_transition_authority": (
                    scene_transition_mode.value
                    if hasattr(scene_transition_mode, "value")
                    else str(scene_transition_mode)
                )
                if scene_transition_mode
                else None,
            },
            "pacing_authority": dict(packet.beat_execution_plan) if packet else {},
            "runtime_budget": dict(packet.episode_runtime_plan) if packet else {},
            "actual_ending_authority": {
                "state": _previous_ending_for_execution(packet, spec),
                "source": "APPROVED_CANONICAL"
                if packet and packet.previous_actual_ending_state
                else "START",
            },
            "environment_authority": {
                # current_temporal_authority's shape (time_of_day/
                # lighting_phase/location/...) is unrelated to the
                # ending-state whitelist; do not filter it with that list.
                "current_temporal_state": (packet.current_temporal_authority if packet else {}),
                "transition_authorized": bool(
                    packet
                    and packet.clip_planning_envelope.get("temporal_transition_authorized", False)
                ),
            },
            "speech_contract": {
                "mode": "SILENT" if spec.is_silent else "DIALOGUE",
                "active_speakers": list(plan.active_speaker_keys),
                "intentional_vocal_events": list(spec.intentional_vocal_events),
                "dialogue_turns": list(speech_summary.get("dialogue_turns", [])),
                "dialogue_sha256": pm_result.dialogue_sha256,
                "timing_budget": dict(quality_report.get("dialogue_timing_budget") or {}),
            },
            "silent_execution_profile": silent_execution_profile,
            "speaker_voice_authority": {
                "valid": True if spec.is_silent else bool(audio_tags),
                "bindings": dict(audio_tags),
            },
        },
    )
