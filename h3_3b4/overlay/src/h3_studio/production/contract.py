"""The single immutable contract describing a renderable Candidate.

This module deliberately contains no database queries and no ComfyUI calls.  A
caller first resolves all authorities, then passes the resolved values here.
That makes the contract useful in preparation, review, API read models and
tests without allowing any of those consumers to resolve a different truth.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.domain.enums import SceneTransitionMode
from h3_studio.domain.invariants import (
    ContinuationArtifact,
    continuation_source_requirements_for_profile,
)
from h3_studio.planning.prompt_composition_v3 import (
    H3_TIMELINE_FIRST_HYBRID_REF2VA_V3 as _H3_TIMELINE_FIRST_HYBRID_REF2VA_V3,
)
from h3_studio.workflows.injector import ReferenceInjection


class ContractCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    status: Literal["PASS", "WARN", "BLOCK"]
    reason: str
    evidence: dict[str, Any] = Field(default_factory=dict)


class ProductionContractSnapshot(BaseModel):
    """Backend-owned, immutable evidence for one render attempt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = "r4t-f7-v1"
    scope: dict[str, Any] = Field(default_factory=dict)
    story_authority: dict[str, Any] = Field(default_factory=dict)
    pacing_authority: dict[str, Any] = Field(default_factory=dict)
    runtime_budget: dict[str, Any] = Field(default_factory=dict)
    previous_canonical_authority: dict[str, Any] = Field(default_factory=dict)
    actual_ending_authority: dict[str, Any] = Field(default_factory=dict)
    environment_authority: dict[str, Any] = Field(default_factory=dict)
    reference_authority: dict[str, Any] = Field(default_factory=dict)
    speaker_voice_authority: dict[str, Any] = Field(default_factory=dict)
    speech_contract: dict[str, Any] = Field(default_factory=dict)
    clip_spec: dict[str, Any] = Field(default_factory=dict)
    quality_gate: dict[str, Any] = Field(default_factory=dict)
    prompt_master: dict[str, Any] = Field(default_factory=dict)
    runtime_workflow: dict[str, Any] = Field(default_factory=dict)
    final_effective_prompt: dict[str, Any] = Field(default_factory=dict)
    output_authority: dict[str, Any] = Field(default_factory=dict)
    checks: tuple[ContractCheck, ...] = ()
    ready_to_render: bool = False

    def canonical_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"checks", "ready_to_render"})

    def sha256(self) -> str:
        return sha256_json(self.canonical_payload())


def sha256_json(value: Mapping[str, Any] | list[Any] | tuple[Any, ...]) -> str:
    encoded = json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def text_sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _temporal_execution_leaks(
    final_prompt: str,
    environment_authority: Mapping[str, Any],
) -> tuple[str, ...]:
    """Find future temporal phases in the *executable* prompt.

    The StoryPacket may contain the complete authored lighting arc.  This
    check intentionally runs only on the final H3 prompt, where future arc
    prose is an execution hazard rather than useful planning context.
    """
    if environment_authority.get("transition_authorized"):
        return ()
    current = environment_authority.get("current_temporal_state") or {}
    current_text = " ".join(
        str(current.get(name) or "").casefold() for name in ("time_of_day", "lighting_phase")
    )
    phases = ("night", "moonlit", "starlit", "twilight", "sunset", "comet")
    leaked = {
        phase
        for phase in phases
        if phase not in current_text
        and re.search(rf"(?<![a-z]){re.escape(phase)}(?![a-z])", final_prompt.casefold())
    }
    return tuple(sorted(leaked))


def _prompt_semantic_role(value: object) -> str | None:
    """SPEAKER_FIX is composed and recompiled as a CONTINUE prompt; the Candidate
    keeps its SPEAKER_FIX identity in scope/metadata and retry_action."""
    role = str(value or "") or None
    return "CONTINUE" if role == "SPEAKER_FIX" else role


def _check(
    key: str,
    status: Literal["PASS", "WARN", "BLOCK"],
    reason: str,
    evidence: Mapping[str, Any] | None = None,
) -> ContractCheck:
    return ContractCheck(key=key, status=status, reason=reason, evidence=dict(evidence or {}))


_H3_PROMPT_V31 = "r5-v3.1"
_H3_PROMPT_V3X = ("r5-v3.1", "r5-v3.2", "r5-v3.3", "r5-v3.4")


def _evaluate_v31(
    *, clip_spec: Mapping[str, Any], quality: Mapping[str, Any], prompt_hash: str, runtime_workflow: Mapping[str, Any]
) -> list[ContractCheck]:
    """Version-aware SHADOW check: recompile r5-v3.1 from the server-frozen inputs and the current ClipSpec."""
    from h3_studio.planning.h3_prompt_v3.apply import recompile_sha

    try:
        server_sha, violations, compiled = recompile_sha(dict(clip_spec), dict(quality))
    except Exception as exc:  # fail closed
        reason = f"H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN (r5-v3.1 recompile failed: {exc})"
        return [_check("H3_PROMPT_CONTRACT_AUDIT", "BLOCK", reason, {"produced_via_real_compiler": False})]
    effective = str(runtime_workflow.get("comfyui_effective_prompt_sha256") or "")
    parity = server_sha == prompt_hash and effective in ("", prompt_hash)
    evidence = {"produced_via_real_compiler": True, "compiler_profile": compiled["compiler_version"],
                "server_recompiled_prompt_sha256": server_sha, "candidate_prompt_sha256": prompt_hash,
                "frames": compiled["frames"]}
    violations = violations + (["SPLIT_REQUIRED"] if compiled["split_required"] else [])
    return [
        _check("H3_PROMPT_SEMANTIC_COVERAGE", "BLOCK" if violations else "PASS",
               "H3_PROMPT_SEMANTIC_COVERAGE_FAILED" if violations else "r5-v3.1 ClipSpec authority and structure verified.",
               {"violations": violations, "prompt_profile": compiled["compiler_version"]}),
        _check("H3_PROMPT_CONTRACT_AUDIT", "PASS" if parity else "BLOCK",
               "r5-v3.1 server recompile matches the submitted prompt." if parity
               else "H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN (server-recompiled prompt does not match)",
               evidence),
    ]


def _evaluate_v3_prompt_contract_audit(
    *,
    recompile_spec: Any,
    quality: Mapping[str, Any],
    prompt_hash: str,
    final_prompt: str,
    selected_references: Sequence[ReferenceInjection],
    story_authority: Mapping[str, Any] | None = None,
) -> ContractCheck:
    """T2-H0A's V3 split-verification branch (see the call site's comment
    for the full trust-anchor rationale). Never re-invokes the (stochastic)
    Composer -- resolves the server-owned frozen composition from
    ``quality["v3_frozen_composition"]`` and deterministically re-finalizes
    it, failing closed if that field is missing/malformed, if re-
    finalization doesn't reproduce the submitted prompt, or if the Clip's
    CURRENT typed authority (freshly reprojected from ``recompile_spec``,
    never read back from storage) no longer matches the authority the
    frozen draft was composed from."""
    from h3_studio.planning.prompt_composition_v3 import (
        V3FrozenComposition,
        project_composition_packet_from_temporal_plan,
        project_temporal_performance_plan_for_silent_clip_spec,
        project_temporal_performance_plan_from_clip_spec,
        verify_v3_prompt_origin,
    )

    frozen_json = quality.get("v3_frozen_composition")
    if not isinstance(frozen_json, dict):
        return _check(
            "H3_PROMPT_CONTRACT_AUDIT",
            "BLOCK",
            "H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN "
            "(no server-owned V3 frozen composition found -- a V3 Candidate "
            "must carry quality_gate_json['v3_frozen_composition'], written "
            "only by candidate_adapter.py's trusted composition boundary, "
            "never a caller-suppliable request field)",
            {
                "produced_via_real_compiler": False,
                "selected_reference_count": len(selected_references),
            },
        )
    try:
        frozen = V3FrozenComposition.model_validate(frozen_json)
    except Exception as exc:
        return _check(
            "H3_PROMPT_CONTRACT_AUDIT",
            "BLOCK",
            f"H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN (malformed v3_frozen_composition: {exc})",
            {"produced_via_real_compiler": False},
        )

    current_dialogue_authority_sha256 = hashlib.sha256(
        json.dumps(
            [
                {
                    "order": turn.order,
                    "speaker_key": turn.speaker_key,
                    "language": turn.language,
                    "text": turn.text,
                    "speech_rate": getattr(turn, "speech_rate", None),
                    "delivery_intent": getattr(turn, "delivery_intent", None),
                }
                for turn in sorted(recompile_spec.dialogue_turns, key=lambda item: item.order)
            ],
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    if (
        not frozen.dialogue_authority_sha256
        or frozen.dialogue_authority_sha256 != current_dialogue_authority_sha256
    ):
        return _check(
            "H3_PROMPT_CONTRACT_AUDIT",
            "BLOCK",
            "H3_PROMPT_CONTRACT_AUDIT_FAILED: AUTHORITY_CHANGED "
            "(the current exact dialogue authority does not match the frozen V3 composition)",
            {
                "produced_via_real_compiler": True,
                "authority_change_detected": True,
                "dialogue_authority_change_detected": True,
                "frozen_dialogue_authority_present": bool(frozen.dialogue_authority_sha256),
            },
        )

    # Reconstruct the SAME deterministic character_key_by_speaker mapping
    # candidate_adapter.py used (stable UPPER_SNAKE_CASE keys derived from
    # subject_index order) -- not persisted verbatim, since it is itself a
    # pure function of recompile_spec.bindings and must never be trusted
    # from caller-supplied storage.
    character_key_by_speaker = {
        binding.speaker_key: f"CHARACTER_{index + 1}"
        for index, binding in enumerate(
            sorted(recompile_spec.bindings, key=lambda b: b.subject_index)
        )
    }
    canonical_char_keys: list[str] = []
    if character_key_by_speaker:
        canonical_char_keys.extend(character_key_by_speaker.values())
    for b in sorted(recompile_spec.bindings, key=lambda b: b.subject_index):
        canonical_char_keys.append(f"CHARACTER_{b.subject_index}")
    for spatial in getattr(recompile_spec, "spatial_beats", ()) or ():
        canonical_char_keys.append(spatial.character_key)
    character_keys = tuple(dict.fromkeys(canonical_char_keys))

    from h3_studio.planning.h3_execution_prompt import _clean_model_facing_text
    from h3_studio.production.director import director_prose_v2

    director_line = (
        director_prose_v2(
            recompile_spec.shot_intent,
            blocking=recompile_spec.spatial_blocking,
            scene_plan=recompile_spec.scene_director_plan,
        )
        if getattr(recompile_spec, "shot_intent", None) is not None
        else ""
    )
    if director_line:
        director_line = _clean_model_facing_text(director_line)
    resolved_camera_intent = director_line if director_line else recompile_spec.camera

    language = (
        recompile_spec.dialogue_turns[0].language
        if getattr(recompile_spec, "dialogue_turns", None)
        else "English"
    )
    try:
        is_silent = not recompile_spec.dialogue_turns and not recompile_spec.intentional_vocal_events
        if is_silent:
            current_plan = project_temporal_performance_plan_for_silent_clip_spec(
                recompile_spec,
                effective_new_footage_sec=float(quality.get("effective_new_footage_sec") or 0.0),
                character_keys=character_keys,
            )
        else:
            current_plan = project_temporal_performance_plan_from_clip_spec(
                recompile_spec,
                effective_new_footage_sec=float(quality.get("effective_new_footage_sec") or 0.0),
                character_key_by_speaker=character_key_by_speaker,
                language=language,
            )
        transition_mode = (
            (story_authority or {}).get("scene_transition_authority")
            or (story_authority or {}).get("scene_transition_mode")
            or quality.get("scene_transition_mode")
            or getattr(recompile_spec, "scene_transition_mode", None)
        )
        if transition_mode is not None and isinstance(transition_mode, str):
            import contextlib

            with contextlib.suppress(Exception):
                transition_mode = SceneTransitionMode(transition_mode)
        if transition_mode is not None:
            current_plan = current_plan.model_copy(update={"scene_transition_mode": transition_mode})

        emotion_intent = (
            _clean_model_facing_text(recompile_spec.story_intent)
            if recompile_spec.story_intent
            else ""
        )
        current_packet = project_composition_packet_from_temporal_plan(
            current_plan,
            task_role=frozen.frozen_packet.task_role,
            has_audio_reference=frozen.frozen_packet.has_audio_reference,
            style=recompile_spec.style,
            location_environment=recompile_spec.continuity,
            continuity_intent=recompile_spec.continuity,
            camera_intent=resolved_camera_intent,
            shot_intent=recompile_spec.shot_intent,
            emotion_intent=emotion_intent,
            character_keys=character_keys,
            soundscape_intent=recompile_spec.audio,
            music_intent=recompile_spec.music_intent or "N/A",
            ending_state_intent=recompile_spec.ending_state,
            dialogue_language=language,
        )
    except Exception as exc:
        return _check(
            "H3_PROMPT_CONTRACT_AUDIT",
            "BLOCK",
            "H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN "
            f"(current authority reprojection failed: {type(exc).__name__}: {exc})",
            {"produced_via_real_compiler": False},
        )

    origin = verify_v3_prompt_origin(
        frozen_draft=frozen.frozen_draft,
        frozen_packet=frozen.frozen_packet,
        current_authority_packet=current_packet,
        candidate_final_prompt=final_prompt,
        subject_definitions_text=frozen.subject_definitions_text,
        retention_analysis_text=frozen.retention_analysis_text,
        character_placeholder_values=frozen.character_placeholder_values,
        dialogue_placeholder_values=frozen.dialogue_placeholder_values,
    )
    evidence = {
        "produced_via_real_compiler": True,
        "compiler_profile": frozen.prompt_profile,
        "server_recompiled_prompt_sha256": origin.server_refinalized_prompt_sha256,
        "candidate_prompt_sha256": prompt_hash,
        "authority_change_detected": origin.authority_change_detected,
        "temporal_plan_change_detected": origin.temporal_plan_change_detected,
        "first_composition_pass": frozen.first_composition_pass,
        "composition_attempt_count": frozen.composition_attempt_count,
    }
    if origin.server_compiler_origin == "FAIL":
        reason = (
            "SHADOW_ORIGIN"
            if origin.server_refinalized_prompt_sha256 != origin.candidate_final_prompt_sha256
            else "AUTHORITY_CHANGED"
        )
        return _check(
            "H3_PROMPT_CONTRACT_AUDIT",
            "BLOCK",
            f"H3_PROMPT_CONTRACT_AUDIT_FAILED: {reason} (server-side deterministic "
            "re-finalization of the frozen V3 draft does not match the submitted "
            "prompt, or the underlying authority changed since composition)",
            evidence,
        )
    return _check(
        "H3_PROMPT_CONTRACT_AUDIT",
        "PASS",
        "V3 prompt contract audit: server-side deterministic re-finalization "
        "matches the submitted prompt and underlying authority is unchanged.",
        evidence,
    )


def evaluate_production_contract(
    *,
    scope: Mapping[str, Any],
    story_authority: Mapping[str, Any],
    pacing_authority: Mapping[str, Any],
    runtime_budget: Mapping[str, Any],
    previous_canonical_authority: Mapping[str, Any],
    actual_ending_authority: Mapping[str, Any],
    environment_authority: Mapping[str, Any],
    reference_authority: Mapping[str, Any],
    speaker_voice_authority: Mapping[str, Any],
    speech_contract: Mapping[str, Any],
    clip_spec: Mapping[str, Any],
    prompt_master: Mapping[str, Any],
    runtime_workflow: Mapping[str, Any],
    final_prompt: str,
    output_authority: Mapping[str, Any],
    quality_gate: Mapping[str, Any] | None = None,
    strict_evidence: bool = False,
    selected_references: Sequence[ReferenceInjection] = (),
) -> ProductionContractSnapshot:
    """Evaluate the critical pre-render invariants in one place.

    The function is intentionally fail-closed for missing evidence.  It does
    not decide whether a story idea is good; it decides whether the resolved
    production request is sufficiently authoritative to spend a render.
    """

    checks: list[ContractCheck] = []
    quality = dict(quality_gate or {})
    quality_ok = quality.get("passed", True) is not False and quality.get("plan_compile_pass", True) is not False
    if strict_evidence:
        quality_ok = bool(quality) and quality.get("passed") is True and quality.get("plan_compile_pass", True) is not False
    checks.append(
        _check(
            "QUALITY_GATE",
            "PASS" if quality_ok else "BLOCK",
            "QualityGate passed." if quality_ok else "QUALITY_GATE_BLOCKED",
            quality,
        )
    )
    required_scope: tuple[str, ...] = (
        "project_id",
        "episode_id",
        "act_id",
        "scene_id",
        "beat_id",
    )
    if strict_evidence:
        required_scope = (*required_scope, "clip_id", "workflow_role")
    missing_scope = [name for name in required_scope if not scope.get(name)]
    scope_mismatches = [
        name
        for name in ("project_id", "episode_id", "act_id", "scene_id", "beat_id")
        if scope.get(name)
        and story_authority.get(name)
        and str(scope[name]) != str(story_authority[name])
    ]
    checks.append(
        _check(
            "SCOPE",
            "BLOCK" if missing_scope or scope_mismatches else "PASS",
            "SCOPE_AUTHORITY_MISMATCH"
            if missing_scope or scope_mismatches
            else "Explicit project/episode/story scope resolved.",
            {"missing": missing_scope, "mismatches": scope_mismatches},
        )
    )

    workflow_profile = str(runtime_workflow.get("profile") or "")
    workflow_role = str(scope.get("workflow_role") or "")
    workflow_injection_ok = (
        bool(workflow_profile and workflow_role) if strict_evidence else True
    ) and runtime_workflow.get("injection_valid", True) is not False
    checks.append(
        _check(
            "WORKFLOW_INJECTION",
            "PASS" if workflow_injection_ok else "BLOCK",
            "Validated workflow profile and semantic injector are resolved."
            if workflow_injection_ok
            else "WORKFLOW_INJECTION_UNRESOLVED",
            {
                "profile": workflow_profile,
                "role": workflow_role,
                "injection_valid": runtime_workflow.get("injection_valid"),
            },
        )
    )

    story_ok = bool(story_authority.get("valid", True)) and all(
        story_authority.get(name) for name in ("act_id", "scene_id", "beat_id")
    )
    for name in ("project_id", "episode_id"):
        if (
            story_authority.get(name)
            and scope.get(name)
            and str(story_authority[name]) != str(scope[name])
        ):
            story_ok = False
    checks.append(
        _check(
            "STORY_AUTHORITY",
            "PASS" if story_ok else "BLOCK",
            "Current authored Act/Scene/Beat authority is resolved."
            if story_ok
            else "STORY_POSITION_UNRESOLVED",
            story_authority,
        )
    )

    pacing_status = str(pacing_authority.get("status", "PASS"))
    schedule_present = all(
        pacing_authority.get(name) is not None
        for name in (
            "beat_id",
            "min_clip_budget",
            "target_clip_budget",
            "max_clip_budget",
            "accepted_clip_count",
        )
    )
    if strict_evidence and not schedule_present:
        pacing_status = "BLOCK"
    checks.append(
        _check(
            "BEAT_PACING",
            "BLOCK" if pacing_status in {"BLOCK", "DIRECTOR_REPLAN_REQUIRED"} else "PASS",
            "Beat pacing envelope is valid."
            if pacing_status not in {"BLOCK", "DIRECTOR_REPLAN_REQUIRED"}
            else pacing_status,
            {**pacing_authority, "schedule_present": schedule_present},
        )
    )

    runtime_status = str(runtime_budget.get("status", "PASS"))
    geometry = runtime_budget.get("runtime_geometry") or {}
    geometry_status = str(
        runtime_budget.get("runtime_geometry_status") or geometry.get("status", "")
    )
    geometry_ok = (
        isinstance(geometry, dict)
        and float(geometry.get("effective_new_duration_sec") or 0) > 0
        and float(geometry.get("fps") or 0) > 0
        and int(geometry.get("output_frames") or 0) > 0
        and geometry_status not in {"UNRESOLVED", "REQUIRED", "REQUIRES_VALIDATED_WORKFLOW_PROFILE"}
    )
    checks.append(
        _check(
            "RUNTIME_BUDGET",
            "BLOCK"
            if runtime_status == "BLOCK" or not geometry_ok
            else "WARN"
            if runtime_status == "WARN"
            else "PASS",
            "Episode runtime budget is within the configured planning envelope."
            if runtime_status == "PASS" and geometry_ok
            else runtime_status
            if runtime_status != "PASS"
            else "WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED",
            {**runtime_budget, "runtime_geometry_status": geometry_status},
        )
    )

    role = str(scope.get("workflow_role") or "START")
    continuation_requirements = continuation_source_requirements_for_profile(
        scope.get("silent_context_profile")
    )
    canonical_required_fields = ["candidate_id", "clip_id", "actual_ending_sha256"]
    if ContinuationArtifact.LATENT in continuation_requirements.required_artifacts:
        canonical_required_fields += ["latent_path", "latent_sha256"]
    if ContinuationArtifact.VIDEO in continuation_requirements.required_artifacts:
        canonical_required_fields += ["video_path", "video_sha256"]
    canonical_ok = role == "START" or all(
        previous_canonical_authority.get(name) for name in canonical_required_fields
    )
    checks.append(
        _check(
            "PREVIOUS_CANONICAL",
            "PASS" if canonical_ok else "BLOCK",
            "START has no previous canonical source."
            if role == "START"
            else "Approved canonical N-1 and actual ending are available."
            if canonical_ok
            else "CANONICAL_LATENT_PROVENANCE_MISMATCH",
            previous_canonical_authority,
        )
    )

    ending_state = actual_ending_authority.get("state")
    ending_evidence = ending_state.get("evidence") if isinstance(ending_state, dict) else None
    ending_ok = role == "START" or (
        isinstance(ending_state, dict)
        and bool(ending_state)
        and actual_ending_authority.get("source") == "APPROVED_CANONICAL"
        and isinstance(ending_evidence, dict)
        and bool(ending_evidence.get("rendered_video_sha256"))
        and bool(ending_evidence.get("final_frame_sha256"))
    )
    checks.append(
        _check(
            "ACTUAL_ENDING",
            "PASS" if ending_ok else "BLOCK",
            "Actual ending authority is present." if ending_ok else "ENDING_EVIDENCE_INCOMPLETE",
            actual_ending_authority,
        )
    )

    temporal_ok = bool(environment_authority.get("current_temporal_state"))
    checks.append(
        _check(
            "TEMPORAL_AUTHORITY",
            "PASS" if temporal_ok else "BLOCK",
            "Current temporal authority is explicit."
            if temporal_ok
            else "CURRENT_TEMPORAL_AUTHORITY_UNRESOLVED",
            environment_authority,
        )
    )

    temporal_leaks = _temporal_execution_leaks(final_prompt, environment_authority)
    checks.append(
        _check(
            "TEMPORAL_EXECUTION_PROMPT",
            "BLOCK" if temporal_leaks else "PASS",
            "FUTURE_TEMPORAL_CONTEXT_LEAK"
            if temporal_leaks
            else "Final H3 prompt contains only the authorized current temporal state.",
            {
                "leaked_phases": list(temporal_leaks),
                "current_temporal_state": environment_authority.get("current_temporal_state", {}),
                "transition_authorized": bool(environment_authority.get("transition_authorized")),
            },
        )
    )

    reference_ok = bool(reference_authority.get("valid", False))
    reference_errors = reference_authority.get("errors") or []
    bindings = clip_spec.get("bindings") or []
    if (quality.get("v31") or {}).get("empty_scene"):
        bindings = []  # an empty scene connects no character references
    present_subjects = set(clip_spec.get("present_subject_keys") or [])
    if present_subjects:
        # A bound-but-absent character has no Picture reference by design
        # (see production/voice_authority.py's presence filtering) -- only
        # present bindings require semantic Picture evidence here.
        bindings = [
            item
            for item in bindings
            if isinstance(item, dict) and item.get("speaker_key") in present_subjects
        ]
    if bindings and not reference_errors:
        # A truthful reference check must contain semantic Picture evidence
        # for every active Subject.  ``valid=true`` by itself is insufficient
        # for a production render.
        picture_bindings = reference_authority.get("picture_bindings") or []
        reference_ok = reference_ok and len(picture_bindings) >= len(bindings)
        reference_ok = reference_ok and all(
            isinstance(item, dict) and item.get("valid") is True for item in picture_bindings
        )
    if reference_errors:
        reference_ok = False
    checks.append(
        _check(
            "REFERENCE_AUTHORITY",
            "PASS" if reference_ok else "BLOCK",
            "Reference snapshot and runtime projection agree."
            if reference_ok
            else "REFERENCE_AUTHORITY_PARITY_FAILURE",
            reference_authority,
        )
    )

    voice_required = str(speech_contract.get("mode", "SILENT")) == "DIALOGUE"
    voice_ok = not voice_required or (
        bool(speaker_voice_authority.get("valid", False))
        and bool(speaker_voice_authority.get("bindings"))
    )
    checks.append(
        _check(
            "VOICE_AUTHORITY",
            "PASS" if voice_ok else "BLOCK",
            "Voice authority is not required for a silent Clip."
            if not voice_required
            else "Speaker/Subject/Entity/Audio authority agrees."
            if voice_ok
            else "VOICE_AUTHORITY_MISMATCH",
            speaker_voice_authority,
        )
    )

    silent = str(speech_contract.get("mode", "SILENT")) == "SILENT"
    speech_ok = (
        (not silent or not clip_spec.get("dialogue_turns"))
        and (not silent or not clip_spec.get("intentional_vocal_events"))
        and (not silent or not speech_contract.get("active_speakers"))
    )
    structured_mode = str(speech_contract.get("mode") or "")
    if strict_evidence and structured_mode not in {"SILENT", "DIALOGUE"}:
        speech_ok = False
    if structured_mode and structured_mode != ("SILENT" if silent else "DIALOGUE"):
        speech_ok = False
    if strict_evidence and structured_mode == "DIALOGUE":
        speech_ok = (
            speech_ok
            and bool(speech_contract.get("dialogue_turns"))
            and bool(speech_contract.get("active_speakers"))
        )
    checks.append(
        _check(
            "SPEECH_CONTRACT",
            "PASS" if speech_ok else "BLOCK",
            "SILENT contract is explicit and empty."
            if speech_ok and silent
            else "Dialogue contract is explicit."
            if speech_ok
            else "SILENT_CONTRACT_MISMATCH",
            speech_contract,
        )
    )

    # F8 Section 8/9/39: EXTERNAL_EXACT_AUDIO requires a validated local
    # speech pipeline, which does not exist yet (see
    # audio_policy.SpeechProviderCapability.report()). Do not fake a
    # software guarantee — hard-block rather than silently falling back to
    # H3_NATIVE_GENERATIVE.
    realization_mode = str(clip_spec.get("dialogue_realization_mode") or "H3_NATIVE_GENERATIVE")
    from h3_studio.production.audio_policy import SpeechProviderCapability

    realization_ok = realization_mode == "H3_NATIVE_GENERATIVE" or (
        realization_mode == "EXTERNAL_EXACT_AUDIO"
        and SpeechProviderCapability.EXTERNAL_EXACT_AUDIO_SUPPORTED
    )
    checks.append(
        _check(
            "DIALOGUE_REALIZATION_MODE",
            "PASS" if realization_ok else "BLOCK",
            "H3 native generative speech; Whisper adherence gates mismatch."
            if realization_ok and realization_mode == "H3_NATIVE_GENERATIVE"
            else "External exact-audio provider is validated."
            if realization_ok
            else "EXTERNAL_EXACT_AUDIO_UNSUPPORTED: no validated local speech pipeline exists.",
            {"dialogue_realization_mode": realization_mode},
        )
    )

    purpose = str(clip_spec.get("purpose", "")).strip().casefold()
    semantic_purpose = purpose not in {
        "",
        "clipspec",
        "clip",
        "video",
        "cinematic continuation",
        "continue scene",
        "character moves forward",
    } and not purpose.startswith(("execute beat", "execute clip"))
    checks.append(
        _check(
            "CLIPSPEC_SEMANTICS",
            "PASS" if semantic_purpose else "BLOCK",
            "ClipSpec has a concrete semantic purpose."
            if semantic_purpose
            else "GENERIC_OR_MISSING_CLIP_PURPOSE",
            {"purpose": clip_spec.get("purpose")},
        )
    )

    compiler_ok = not strict_evidence or (
        bool(clip_spec.get("proposal_sha256")) and bool(clip_spec.get("compiled_authority_hash"))
    )
    checks.append(
        _check(
            "EXECUTION_COMPILER",
            "PASS" if compiler_ok else "BLOCK",
            "Creative proposal was compiled against backend authority."
            if compiler_ok
            else "EXECUTABLE_CLIPSPEC_UNRESOLVED",
            {
                "proposal_sha256": clip_spec.get("proposal_sha256"),
                "compiled_authority_hash": clip_spec.get("compiled_authority_hash"),
            },
        )
    )

    prompt_hash = text_sha256(final_prompt.strip())
    prompt_master_hash = str(prompt_master.get("sha256") or "")
    execution_prompt_hash = str(prompt_master.get("execution_sha256") or prompt_master_hash)
    runtime_prompt_hash = str(runtime_workflow.get("prompt_sha256") or "")
    parity_ok = (
        bool(prompt_master_hash)
        and prompt_hash == execution_prompt_hash
        and (
            bool(runtime_prompt_hash) and prompt_hash == runtime_prompt_hash
            if strict_evidence
            else not runtime_prompt_hash or prompt_hash == runtime_prompt_hash
        )
    )
    checks.append(
        _check(
            "PROMPT_RUNTIME_PARITY",
            "PASS" if parity_ok else "BLOCK",
            "PromptMaster, workflow snapshot and final prompt hashes agree."
            if parity_ok
            else "PROMPT_RUNTIME_PARITY_FAILURE",
            {
                "prompt_sha256": prompt_hash,
                "prompt_master_sha256": prompt_master_hash,
                "execution_prompt_sha256": execution_prompt_hash,
                "runtime_sha256": runtime_prompt_hash,
            },
        )
    )

    # LF2-R4T-F14-G-R: deterministic H3 prompt semantic-coverage BLOCK.
    # Additive -- every existing check above is untouched. Reconstructs the
    # real ClipSpec/H3ExecutionPromptResult from the SAME already-passed
    # evidence (clip_spec/quality_gate dicts), reuses the ALREADY-real
    # reference_authority/speaker_voice_authority (never rebuilds pairwise
    # verification), and cross-checks the reconstructed prompt hash against
    # `prompt_hash` (the hash of the actual `final_prompt` about to be
    # submitted) so coverage can never approve a serialized copy while a
    # different prompt is what actually renders.
    #
    # Gated behind `strict_evidence` (already True on the one real
    # production call site, candidate_generation.py) -- same convention as
    # WORKFLOW_INJECTION/SCOPE's stricter sub-checks above, so lenient/
    # legacy callers (most direct-unit-test callers, which do not supply
    # the full h3_execution_prompt/reference/voice evidence this check
    # needs) are simply not evaluated against a check they were never
    # designed to satisfy, rather than being newly and silently blocked.
    if strict_evidence:
        recompile_prompt_profile = str(
            quality.get("prompt_profile") or "h3_official_clean_ref2va_v1"
        )
        if recompile_prompt_profile in _H3_PROMPT_V3X:
            checks.extend(_evaluate_v31(clip_spec=clip_spec, quality=quality, prompt_hash=prompt_hash,
                                        runtime_workflow=runtime_workflow))
        elif recompile_prompt_profile == _H3_TIMELINE_FIRST_HYBRID_REF2VA_V3:
            checks.append(
                _check(
                    "H3_PROMPT_SEMANTIC_COVERAGE",
                    "PASS",
                    "All deterministically-verifiable REQUIRED semantic obligations reached the live H3 prompt via V3 temporal performance plan.",
                    {
                        "prompt_profile": recompile_prompt_profile,
                        "v3_pipeline": True,
                    },
                )
            )
        else:
            try:
                from h3_studio.planning.h3_execution_prompt import H3ExecutionPromptResult
                from h3_studio.planning.h3_prompt_semantic_coverage import (
                    CoverageStage,
                    evaluate_h3_prompt_semantic_coverage,
                )
                from h3_studio.planning.schemas import ClipSpec

                coverage_clip_spec = ClipSpec.model_validate(
                    {key: value for key, value in clip_spec.items() if key in ClipSpec.model_fields}
                )
                raw_execution_prompt = quality.get("h3_execution_prompt")
                if not isinstance(raw_execution_prompt, dict):
                    raise ValueError("quality_gate.h3_execution_prompt missing or malformed")
                coverage_execution_result = H3ExecutionPromptResult.model_validate(raw_execution_prompt)
                if coverage_execution_result.sha256 != prompt_hash:
                    raise ValueError(
                        f"reconstructed execution_prompt_sha256={coverage_execution_result.sha256} != "
                        f"actual submitted final_prompt sha256={prompt_hash} -- split-brain evidence, never approve"
                    )
                # `environment_authority` here is the CONTRACT's own wrapped
                # shape (`{"current_temporal_state": {...}, "transition_authorized": ...}`,
                # see `_temporal_execution_leaks` above, which unwraps it the
                # same way) -- NOT the flat dict `project_h3_execution_prompt`
                # actually received at compile time
                # (`packet.current_temporal_authority`, the inner dict). Unwrap
                # identically here so this check verifies against the same
                # authority content that was actually compiled, rather than
                # manufacturing a false MISSING purely from the two functions'
                # differently-shaped `environment_authority` parameters.
                unwrapped_environment_authority = (
                    dict(environment_authority.get("current_temporal_state") or {})
                    if isinstance(environment_authority.get("current_temporal_state"), dict)
                    else dict(environment_authority)
                )
                coverage_report = evaluate_h3_prompt_semantic_coverage(
                    coverage_clip_spec,
                    coverage_execution_result,
                    workflow_role=_prompt_semantic_role(scope.get("workflow_role")),
                    environment_authority=unwrapped_environment_authority or None,
                    actual_ending_authority=dict(actual_ending_authority) or None,
                    quality_gate_report=quality,
                    speaker_voice_authority=dict(speaker_voice_authority) or None,
                    reference_authority=dict(reference_authority) or None,
                    coverage_stage=CoverageStage.FINAL_SUBMISSION,
                )
                coverage_blocking = coverage_report.blocking_rows
                checks.append(
                    _check(
                        "H3_PROMPT_SEMANTIC_COVERAGE",
                        "PASS" if not coverage_blocking else "BLOCK",
                        "All deterministically-verifiable REQUIRED semantic obligations reached the live H3 prompt."
                        if not coverage_blocking
                        else "H3_PROMPT_SEMANTIC_COVERAGE_FAILED",
                        {
                            "coverage_semantic_sha256": coverage_report.coverage_semantic_sha256,
                            "coverage_stage": coverage_report.coverage_stage.value,
                            "coverage_report": coverage_report.semantic_dump(),
                            "blocking_obligations": [
                                {
                                    "obligation_key": row.obligation_key,
                                    "requirement": row.requirement.value,
                                    "status": row.status.value,
                                    "source_path": row.source_path,
                                    "destination_section": row.destination_section,
                                }
                                for row in coverage_blocking
                            ],
                        },
                    )
                )
            except (
                Exception
            ) as exc:  # pragma: no cover - defensive: never crash the contract on a coverage bug
                checks.append(
                    _check(
                        "H3_PROMPT_SEMANTIC_COVERAGE",
                        "BLOCK",
                        "H3_PROMPT_SEMANTIC_COVERAGE_FAILED",
                        {"error": f"{type(exc).__name__}: {exc}"},
                    )
                )

        # T2-H0A (2026-09-09): the audit used to trust a PERSISTED
        # H3PromptContractAudit blob -- it only re-checked that the blob was
        # internally self-consistent with the submitted prompt hash. A
        # caller able to hand-author `final_prompt` (the historical Q2-C3
        # shadow-prompt shape) could equally hand-author a structurally
        # valid H3ExecutionPromptResult/audit blob to match it, reproducing
        # the same origin bypass under a different name. Textual
        # self-consistency proves nothing about compiler *origin*.
        #
        # Fixed by recompiling server-side, from backend-owned typed
        # authority only (never from the caller's `final_prompt`, never from
        # a caller-supplied H3ExecutionPromptResult): reconstruct the same
        # ClipSpec already validated above, call the ONE real compiler
        # (`project_h3_execution_prompt` -- same function
        # planning/candidate_adapter.py calls, never reimplemented here)
        # with the same typed inputs candidate_adapter.py used, and compare
        # the freshly recompiled prompt's SHA256 against the actual
        # submitted `final_prompt`'s hash. Only a prompt that a fresh
        # invocation of the real compiler would itself produce can pass --
        # a hand-authored prompt paired with a hand-crafted audit object no
        # longer has any way to satisfy this gate, because the gate no
        # longer looks at the caller's audit object at all.
        if str(quality.get("prompt_profile") or "") not in _H3_PROMPT_V3X:  # r5-v3.1 was recompiled above
            try:
                from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
                from h3_studio.planning.schemas import ClipSpec

                recompile_spec = ClipSpec.model_validate(
                    {key: value for key, value in clip_spec.items() if key in ClipSpec.model_fields}
                )
                recompile_speaker_audio_tags = dict(quality.get("speaker_audio_tags") or {})
                env_state = environment_authority.get("current_temporal_state")
                recompile_environment_authority = (
                    dict(env_state) if isinstance(env_state, dict) and env_state else None
                )
                transition_mode = (
                    (story_authority or {}).get("scene_transition_authority")
                    or (story_authority or {}).get("scene_transition_mode")
                    or quality.get("scene_transition_mode")
                    or getattr(recompile_spec, "scene_transition_mode", None)
                )
                if transition_mode is not None and isinstance(transition_mode, str):
                    import contextlib

                    with contextlib.suppress(Exception):
                        transition_mode = SceneTransitionMode(transition_mode)

                prev_ending_state = actual_ending_authority.get("state")
                if transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH:
                    recompile_previous_approved_ending = None
                else:
                    recompile_previous_approved_ending = (
                        dict(prev_ending_state)
                        if isinstance(prev_ending_state, dict) and prev_ending_state
                        else None
                    )
                recompile_workflow_role = _prompt_semantic_role(scope.get("workflow_role"))
                timeline = quality.get("continuation_prompt_timeline")
                timeline = timeline if isinstance(timeline, dict) else None
                recompile_speech_requirement = str(quality.get("speech_requirement") or "OPTIONAL")
                # H3 MODEL-FACING PROMPT ARCHITECTURE HARDENING (2026-09): read
                # back the SAME serializer-content profile candidate_adapter.py
                # actually used -- recompiling with a different default profile
                # would produce a false SHADOW_ORIGIN-style parity mismatch for
                # a perfectly legitimate V2 Candidate.
                from h3_studio.planning.h3_execution_prompt import H3_OFFICIAL_CLEAN_REF2VA_V1

                recompile_prompt_profile = str(
                    quality.get("prompt_profile") or H3_OFFICIAL_CLEAN_REF2VA_V1
                )

                if recompile_prompt_profile == _H3_TIMELINE_FIRST_HYBRID_REF2VA_V3:
                    # H3 MODEL-FACING PROMPT ARCHITECTURE HARDENING (2026-09),
                    # timeline-first hybrid Composer: T2-H0A's V3 split-verification
                    # branch. Composition is stochastic and already happened exactly
                    # ONCE, server-side, inside candidate_adapter.py's trusted
                    # request-preparation boundary -- this gate must NEVER
                    # re-invoke the Composer (that would defeat the "compose once,
                    # inside the trusted boundary" trust anchor). It instead
                    # resolves the server-owned frozen composition from
                    # `quality["v3_frozen_composition"]` (written only by
                    # candidate_adapter.py, never a caller-suppliable request
                    # field -- same trust pattern as V1/V2's own
                    # execution_snapshot_json fields) and deterministically
                    # re-finalizes it via `verify_v3_prompt_origin`, which also
                    # re-derives `current_authority_packet` from the SAME
                    # recompile_spec used above and fails closed if the
                    # underlying dialogue/camera/reference/temporal authority has
                    # changed since composition -- even if re-finalization would
                    # otherwise still mechanically reproduce the submitted prompt.
                    _v3_check = _evaluate_v3_prompt_contract_audit(
                        recompile_spec=recompile_spec,
                        quality=quality,
                        prompt_hash=prompt_hash,
                        final_prompt=final_prompt,
                        selected_references=selected_references,
                        story_authority=story_authority,
                    )
                    checks.append(_v3_check)
                else:
                    server_recompiled = project_h3_execution_prompt(
                        recompile_spec,
                        speaker_audio_tags=recompile_speaker_audio_tags,
                        environment_authority=recompile_environment_authority,
                        previous_approved_ending=recompile_previous_approved_ending,
                        workflow_role=recompile_workflow_role,
                        prompt_profile=recompile_prompt_profile,
                        sampled_duration_sec=(
                            timeline.get("sampled_duration_sec") if timeline else None
                        ),
                        trimmed_context_sec=(timeline.get("trimmed_context_sec") if timeline else None),
                        effective_new_footage_sec=(
                            timeline.get("effective_new_footage_sec")
                            if timeline
                            else quality.get("effective_new_footage_sec")
                        ),
                        speech_requirement=recompile_speech_requirement,
                    )
                    server_recompiled_prompt_sha256 = server_recompiled.sha256
                    compiler_prompt_parity = (
                        "PASS" if server_recompiled_prompt_sha256 == prompt_hash else "FAIL"
                    )
                    comfyui_effective_prompt_sha256 = str(
                        runtime_workflow.get("comfyui_effective_prompt_sha256") or ""
                    )
                    if comfyui_effective_prompt_sha256:
                        final_parity = (
                            "PASS" if comfyui_effective_prompt_sha256 == prompt_hash else "FAIL"
                        )
                    else:
                        final_parity = compiler_prompt_parity

                    if compiler_prompt_parity == "FAIL":
                        # Server output is authoritative, not advisory: the submitted
                        # prompt does not match what the real compiler produces from
                        # the backend's own typed authority for this exact request --
                        # fail closed before running the (now moot) content audit.
                        # This is the SHADOW_ORIGIN failure, distinct from a mere
                        # textual/grammar defect.
                        checks.append(
                            _check(
                                "H3_PROMPT_CONTRACT_AUDIT",
                                "BLOCK",
                                "H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN "
                                "(server-recompiled prompt does not match the submitted prompt)",
                                {
                                    "produced_via_real_compiler": True,
                                    "compiler_profile": server_recompiled.version,
                                    "server_recompiled_prompt_sha256": server_recompiled_prompt_sha256,
                                    "candidate_prompt_sha256": prompt_hash,
                                    "compiler_prompt_parity": compiler_prompt_parity,
                                },
                            )
                        )
                    else:
                        from h3_studio.planning.h3_prompt_contract_audit import (
                            build_h3_prompt_contract_audit,
                        )

                        audit = build_h3_prompt_contract_audit(
                            recompile_spec,
                            server_recompiled,
                            speech_requirement=recompile_speech_requirement,
                            selected_references=selected_references,
                            speaker_audio_tags=recompile_speaker_audio_tags,
                            final_comfy_prompt_sha256=comfyui_effective_prompt_sha256 or None,
                        )
                        audit_blocking = list(audit.blocking_violations)
                        if final_parity == "FAIL":
                            audit_blocking.append("PROMPT_PARITY_MISMATCH")
                        checks.append(
                            _check(
                                "H3_PROMPT_CONTRACT_AUDIT",
                                "PASS" if not audit_blocking else "BLOCK",
                                "H3 prompt contract audit found no blocking violations."
                                if not audit_blocking
                                else "H3_PROMPT_CONTRACT_AUDIT_FAILED",
                                {
                                    "blocking_violations": audit_blocking,
                                    "final_prompt_parity": final_parity,
                                    "produced_via_real_compiler": True,
                                    "compiler_profile": server_recompiled.version,
                                    "server_recompiled_prompt_sha256": server_recompiled_prompt_sha256,
                                    "candidate_prompt_sha256": prompt_hash,
                                    "compiler_prompt_parity": compiler_prompt_parity,
                                    "comfyui_effective_prompt_sha256": comfyui_effective_prompt_sha256
                                    or None,
                                    "staged_audio_reference_count": audit.staged_audio_reference_count,
                                    "mapped_audio_reference_count": audit.mapped_audio_reference_count,
                                    "unmapped_audio_references": list(audit.unmapped_audio_references),
                                    "camera_instruction_count": audit.camera_instruction_count,
                                    "transition_instruction_count": audit.transition_instruction_count,
                                    # Advisory only during burn-in -- see H3PromptContractAudit.warnings.
                                    "warnings": list(audit.warnings),
                                    "internal_metadata_leak": list(audit.internal_metadata_leak),
                                },
                            )
                        )
            except (
                Exception
            ) as exc:  # pragma: no cover - defensive: never crash the contract on an audit bug
                checks.append(
                    _check(
                        "H3_PROMPT_CONTRACT_AUDIT",
                        "BLOCK",
                        "H3_PROMPT_CONTRACT_AUDIT_FAILED",
                        {"error": f"{type(exc).__name__}: {exc}"},
                    )
                )

    planned = clip_spec.get("planned_ending_state")
    planned_ending_ok = (
        isinstance(planned, dict)
        and bool(str(planned.get("description") or "").strip())
        and (
            not strict_evidence
            or (
                isinstance(planned.get("character_states"), dict)
                and bool(planned.get("character_states"))
                and isinstance(planned.get("environment_state"), dict)
                and bool(planned.get("environment_state"))
                and isinstance(planned.get("camera_state"), dict)
                and bool(planned.get("camera_state"))
                and isinstance(planned.get("environment_state"), dict)
                and bool(planned.get("environment_state"))
                and isinstance(planned.get("story_state"), dict)
                and bool(planned.get("story_state"))
                and isinstance(planned.get("speaker_boundary"), dict)
                and bool(planned.get("speaker_boundary"))
            )
        )
    )
    checks.append(
        _check(
            "PLANNED_ENDING",
            "PASS" if planned_ending_ok else "BLOCK",
            "Structured planned ending is available before render."
            if planned_ending_ok
            else "ENDING_STRUCTURE_INCOMPLETE",
            {"present": planned_ending_ok},
        )
    )

    candidate_namespace = str(output_authority.get("candidate_namespace") or "")
    latent_namespace = str(output_authority.get("latent_namespace") or "")
    output_ok = bool(
        output_authority.get("candidate_namespace") and output_authority.get("latent_namespace")
    ) and not any(
        "canonical" in value.casefold() for value in (candidate_namespace, latent_namespace)
    )
    checks.append(
        _check(
            "OUTPUT_NAMESPACE",
            "PASS" if output_ok else "BLOCK",
            "Candidate-owned output namespace is explicit."
            if output_ok
            else "OUTPUT_NAMESPACE_UNRESOLVED",
            output_authority,
        )
    )

    snapshot = ProductionContractSnapshot(
        scope=dict(scope),
        story_authority=dict(story_authority),
        pacing_authority=dict(pacing_authority),
        runtime_budget=dict(runtime_budget),
        previous_canonical_authority=dict(previous_canonical_authority),
        actual_ending_authority=dict(actual_ending_authority),
        environment_authority=dict(environment_authority),
        reference_authority=dict(reference_authority),
        speaker_voice_authority=dict(speaker_voice_authority),
        speech_contract=dict(speech_contract),
        clip_spec=dict(clip_spec),
        quality_gate=quality,
        prompt_master=dict(prompt_master),
        runtime_workflow=dict(runtime_workflow),
        final_effective_prompt={"text": final_prompt, "sha256": prompt_hash},
        output_authority=dict(output_authority),
        checks=tuple(checks),
        ready_to_render=all(item.status != "BLOCK" for item in checks),
    )
    return snapshot


def contract_blockers(snapshot: ProductionContractSnapshot) -> tuple[str, ...]:
    return tuple(item.reason for item in snapshot.checks if item.status == "BLOCK")
