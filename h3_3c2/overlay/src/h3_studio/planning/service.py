from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, cast

from pydantic import BaseModel, ValidationError

from h3_studio.integrations.llm.errors import LLMProviderError, LLMProviderResponseError
from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMMessage,
    LLMProvider,
)
from h3_studio.planning.context_adequacy import evaluate_context_adequacy
from h3_studio.planning.context_cache import (
    DEFAULT_PLANNER_CONTEXT_CACHE,
    PlannerContextCache,
    split_planner_payload,
)
from h3_studio.planning.dialogue_mode_envelope import build_dialogue_mode_envelope
from h3_studio.planning.execution_contract import parse_and_compile_clip_proposal
from h3_studio.planning.prompt_master import PromptMaster
from h3_studio.planning.schema_builder import (
    build_arc_underfill_repair_schema,
    build_dialogue_mode_selector_schema,
    build_llm_clip_schema,
)
from h3_studio.planning.schemas import (
    ClipSpec,
    DialogueMode,
    DialogueModeDecision,
    LLMClipProposal,
    StoryPacket,
)
from h3_studio.planning.system_prompts import (
    ARC_UNDERFILL_REPAIR_SYSTEM_PROMPT,
    CLIP_SPEC_SYSTEM_PROMPT,
    DIALOGUE_MODE_SELECTION_SYSTEM_PROMPT,
    REPAIR_SYSTEM_PROMPT,
    STORY_PACKET_SYSTEM_PROMPT,
)
from h3_studio.production.ending_state import ensure_planned_ending_state
from h3_studio.production.quality_contracts import (
    SPEECH_OPERATING_ENVELOPE_POLICY_VERSION,
    classify_speech_occupancy_policy,
    evaluate_speech_operating_point,
    evaluate_story_requirement_completeness,
)
from h3_studio.production.speech_contract import build_dialogue_timing_budget
from h3_studio.story.packet import build_planner_input_payload, stable_planner_json
from h3_studio.story.speech_authority import (
    SpeechAuthorityViolation,
    SpeechRequirement,
    assert_speech_requirement_satisfied,
    resolved_speech_requirement_from_payload,
)
from h3_studio.story.structured_events import normalize_beat_events


def _packet_speech_requirement(packet: StoryPacket) -> SpeechRequirement:
    return resolved_speech_requirement_from_payload(packet.speech_requirement)


class PlanningServiceError(ValueError):
    """A planning response was unavailable or failed deterministic validation."""

    def __init__(self, message: str, *, evidence: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.evidence = evidence or {}


@dataclass
class PlanningAttempt:
    attempt: int
    phase: str
    status: str
    response: dict[str, Any] = field(default_factory=dict)
    clip_spec: dict[str, Any] | None = None
    validation: dict[str, Any] = field(default_factory=dict)
    critique: dict[str, Any] | None = None
    changed_fields: list[str] = field(default_factory=list)
    failure_category: str | None = None
    # LF2-R4T-F14-Q2: this attempt's raw dialogue_mode selection, captured
    # here (not re-derived from "the last LLM response") because the D1
    # reactive-continuation fallback walks attempts in reverse to find the
    # one whose timing validation actually blocked -- that attempt is not
    # always the last one in the list, and dialogue_mode never survives into
    # clip_spec (see execution_contract.compile_llm_proposal).
    raw_dialogue_mode: str | None = None
    dialogue_mode_source: str | None = None
    dialogue_arc_proposal_dropped: bool = False
    # B2-R1E: per-round character-presence diagnostics (Section 18). Additive
    # only, never required by any consumer -- see
    # _presence_repair_diagnostics for the exact shape.
    presence_diagnostics: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt,
            "phase": self.phase,
            "status": self.status,
            "response": self.response,
            "clip_spec": self.clip_spec,
            "validation": self.validation,
            "critique": self.critique,
            "changed_fields": self.changed_fields,
            "failure_category": self.failure_category,
            "raw_dialogue_mode": self.raw_dialogue_mode,
            "dialogue_mode_source": self.dialogue_mode_source,
            "dialogue_arc_proposal_dropped": self.dialogue_arc_proposal_dropped,
            "presence_diagnostics": self.presence_diagnostics,
        }


def _authored_line_ids(packet: StoryPacket) -> tuple[str, ...]:
    """LF2-R4T-F14-Q2P-R: the exact backend-authored line identifiers valid
    for this request, using the same lookup order
    ``execution_contract.compile_llm_proposal`` uses to resolve a turn's
    ``line_id`` against ``packet.authored_dialogue_lines`` (``line_id`` or
    ``line_key`` or ``id``), so the schema-level constraint and the
    compiler's actual matching stay a single source of truth."""
    ids: list[str] = []
    for item in packet.authored_dialogue_lines:
        if not isinstance(item, dict) or not item.get("text"):
            continue
        identifier = item.get("line_id") or item.get("line_key") or item.get("id")
        if identifier:
            ids.append(str(identifier))
    return tuple(dict.fromkeys(ids))


def _classify_failure(exc: Exception) -> str:
    """Tag a planning-attempt failure into the F12 taxonomy for evidence/soak
    reporting. This is a labeling change only -- it does not alter which
    retry path is taken (see the call site's existing, behaviorally-unchanged
    branching), so it cannot regress R2's validated soak results.
    """
    if isinstance(exc, LLMProviderError):
        return "MODEL_TRANSIENT"
    return "JSON_SCHEMA_FAILURE"


class PlanningService:
    """Turn LLM data into a validated ClipSpec and deterministic H3 prompt."""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        max_repairs: int = 1,
        context_cache: PlannerContextCache | None = None,
        profile_key: str = "qwen3.6-35b-a3b",
        output_tokens: int = 1536,
        two_stage_dialogue_planning_enabled: bool = True,
        director_planning_enabled: bool = False,
        director_voice_config: Any = None,
        director_calibration: Any = None,
        director_headroom_profile: str = "STANDARD",
    ) -> None:
        self.provider = provider
        self.max_repairs = max_repairs
        self.prompt_master = PromptMaster()
        self.context_cache = context_cache or DEFAULT_PLANNER_CONTEXT_CACHE
        self.profile_key = profile_key
        if output_tokens < 256:
            raise ValueError("planner output budget is too small")
        self.output_tokens = output_tokens
        # LF2-R4T-F14-Q2P: the promoted rollback flag (AppSettings.
        # two_stage_dialogue_planning_enabled), read once at service
        # construction. plan_active() is the one central entry point live
        # production call sites should use; plan()/plan_two_stage() both
        # remain independently callable for comparison, benchmarking, or an
        # explicit emergency rollback.
        self.two_stage_dialogue_planning_enabled = two_stage_dialogue_planning_enabled
        # P12.14: Multi-Clip Dialogue Director is an EXPLICIT opt-in (default off).  With the flag off every
        # existing entry point behaves exactly as before; a director proposal supplied while it is off is
        # rejected (never silently ignored).
        self.director_planning_enabled = director_planning_enabled
        self.director_voice_config = director_voice_config
        self.director_calibration = director_calibration
        self.director_headroom_profile = director_headroom_profile
        self.last_planning_evidence: dict[str, Any] = {}

    async def plan_active(
        self,
        packet: StoryPacket,
        creative_direction: str = "",
        *,
        director_proposal: Any = None,
    ) -> ClipSpec:
        """The one central dialogue-Clip planning entry point live
        production call sites should use. Dispatches to the promoted
        two-stage planner or the single-stage planner based on this
        service's ``two_stage_dialogue_planning_enabled`` flag -- exactly
        one path is live per call, never both.

        P12.14: ``director_proposal`` (a typed CreativeDialogueProposal) selects the opt-in Director path; it
        is rejected unless ``director_planning_enabled`` was set on this service."""
        if director_proposal is not None:
            return await self.plan_with_director(packet, creative_direction, director_proposal=director_proposal)
        if self.two_stage_dialogue_planning_enabled:
            return await self.plan_two_stage(packet, creative_direction)
        return await self.plan(packet, creative_direction)

    async def plan_with_director(
        self,
        packet: StoryPacket,
        creative_direction: str = "",
        *,
        director_proposal: Any,
    ) -> ClipSpec:
        """P12.14 opt-in: plan THIS Clip with the normal planner, then bind the Cydonia Multi-Clip Director's
        allocation to it through the EXISTING DialogueArc mechanism (``spec._dialogue_arc_plan`` ->
        candidate adapter -> ``materialize_dialogue_arc``).  Fails closed on any identity / schema / timing
        mismatch.  Only THIS Clip's lines reach the planner prompt (no future-turn leakage); the speculative
        future stays in the sidecar.  Nothing is approved, promoted or persisted here."""
        from h3_studio.planning.creative_dialogue_director import (
            CONTINUE_NEW_FOOTAGE_SEC,
            SIDECAR_SCHEMA,
            START_NEW_FOOTAGE_SEC,
            CreativeDialogueProposal,
            compile_director_proposal,
        )
        from h3_studio.production.adaptive_speech_timing import AdaptiveSpeechDurationModel, VoicePaceConfig
        from h3_studio.production.dialogue_arc import SCHEMA_VERSION as ARC_SCHEMA_VERSION

        def _fail(code: str, detail: str = "") -> PlanningServiceError:
            self.last_planning_evidence = {"status": "REPLAN_REQUIRED", "error_code": code, "creative_director": {"status": "REJECTED", "reason": code, "detail": detail[:400]}}
            return PlanningServiceError(f"REPLAN_REQUIRED: {code}", evidence=self.last_planning_evidence)

        if not self.director_planning_enabled:
            raise _fail("DIRECTOR_PLANNING_NOT_ENABLED")
        try:
            proposal = (
                director_proposal
                if isinstance(director_proposal, CreativeDialogueProposal)
                else CreativeDialogueProposal.model_validate(director_proposal)
            )
        except (TypeError, ValueError) as exc:
            raise _fail("DIRECTOR_PROPOSAL_SCHEMA_INVALID", str(exc)) from exc
        envelope = packet.speech_production_envelope or {}
        footage = envelope.get("effective_new_footage_sec")
        if not isinstance(footage, (int, float)):
            raise _fail("DIRECTOR_FOOTAGE_AUTHORITY_MISSING")
        if abs(float(footage) - START_NEW_FOOTAGE_SEC) < 0.01:
            first_kind = "START"
        elif abs(float(footage) - CONTINUE_NEW_FOOTAGE_SEC) < 0.01:
            first_kind = "CONTINUE"
        else:
            raise _fail("DIRECTOR_FOOTAGE_NOT_START_OR_CONTINUE", f"effective_new_footage_sec={footage}")
        model = AdaptiveSpeechDurationModel(self.director_voice_config or VoicePaceConfig(), self.director_calibration)
        beat_id = str((packet.beat_execution_plan or {}).get("beat_id") or "")
        result = compile_director_proposal(
            proposal, continuation_id=str(uuid.uuid4()), duration_model=model, first_clip_kind=first_kind, beat_id=beat_id,
            headroom_profile=self.director_headroom_profile,
        )
        if not result.ok or result.arc_plan is None:
            raise _fail("DIRECTOR_ALLOCATION_REJECTED", "; ".join(result.errors))
        if result.sidecar.get("schema") != SIDECAR_SCHEMA or result.arc_plan.schema_version != ARC_SCHEMA_VERSION:
            raise _fail("DIRECTOR_SCHEMA_VERSION_MISMATCH")
        if abs(float(result.timing_records[0]["new_footage_sec"]) - float(footage)) > 0.01:
            raise _fail("DIRECTOR_TIMING_MISMATCH")
        first = result.arc_plan.segments[0]
        if first.is_silent or not first.turns:
            # a silent opening segment is legal arc content but cannot be bound to a dialogue Clip plan here
            raise _fail("DIRECTOR_FIRST_SEGMENT_NOT_SPOKEN")
        current_lines = [{"speaker_key": t.speaker_key, "text": t.text} for t in first.turns]
        note = (
            "\n\n[STUDIO DIALOGUE AUTHORITY - this Clip only] The exact lines for THIS Clip are fixed by the studio, in order: "
            + json.dumps(current_lines, ensure_ascii=False)
            + ". Plan action, camera and listener behaviour around them; do not add, drop or reword lines."
        )
        spec = await self.plan(packet, (creative_direction or "") + note)
        if result.arc_plan.segment_count > 1:
            object.__setattr__(spec, "_dialogue_arc_plan", result.arc_plan.model_dump(mode="json"))
        object.__setattr__(spec, "_creative_director_sidecar", result.sidecar)
        evidence = dict(self.last_planning_evidence or {})
        evidence["creative_director"] = {
            "status": "ACCEPTED",
            "continuation_id": result.arc_plan.continuation_id,
            "segment_count": result.arc_plan.segment_count,
            "proposal_sha256": result.sidecar["proposal_sha256"],
            "first_clip_kind": first_kind,
            "speculative_future": result.sidecar["speculative_future"],
        }
        self.last_planning_evidence = evidence
        return spec

    async def plan(
        self,
        packet: StoryPacket,
        creative_direction: str = "",
        *,
        dialogue_mode_override: DialogueMode | None = None,
    ) -> ClipSpec:
        """Single-stage planning call.

        LF2-R4T-F14-Q2P: ``dialogue_mode_override`` is set only by
        ``plan_two_stage``'s Stage B, after Stage A has already chosen a
        mode -- it locks the request schema so the model cannot contradict
        that choice (see ``schema_builder.build_llm_clip_schema``). Left
        unset, this method's behavior is byte-for-byte identical to before
        Q2P: a free-choice single-stage call.
        """
        from h3_studio.planning.quality_gate import validate_clip_quality

        remaining = packet.progress.get("remaining_clip_budget", 1)
        if remaining <= 0:
            raise PlanningServiceError("REPLAN_REQUIRED")

        # The model receives only a creative proposal schema.  Backend
        # bindings, workflow and canonical authority are compiled afterwards.
        # LF2-R4T-F13: proposed_realized_event_ids is only present in the
        # schema at all when the current scheduled unit leaves a genuine
        # choice among more than one event -- otherwise the model cannot
        # emit it (see schema_builder.build_llm_clip_schema).
        # LF2-R4T-F14-A: instrumentation only -- this timer measures context
        # assembly (schema build + planner-input payload build + stable/
        # dynamic split) without changing what is built or how. See
        # docs/LF2-R4T-F14-A-ACCEPTANCE-REPORT.md for methodology.
        context_assembly_started = time.perf_counter()
        beat_plan_for_schema = packet.beat_execution_plan or {}
        schema = build_llm_clip_schema(
            tuple(str(item) for item in (beat_plan_for_schema.get("allowed_event_ids_this_clip") or ())),
            tuple(packet.valid_speakers),
            fixed_dialogue_mode=dialogue_mode_override,
            authored_line_ids=_authored_line_ids(packet),
        )
        planner_payload = build_planner_input_payload(
            packet, creative_direction=creative_direction
        )
        planner_payload_json = stable_planner_json(planner_payload)
        payload_parts = split_planner_payload(
            planner_payload,
            profile_key=self.profile_key,
            cache=self.context_cache,
        )
        context_assembly_ms = round((time.perf_counter() - context_assembly_started) * 1000)
        # LF2-R4T-F14-B: validates/projects the payload just built above; it
        # is not a second Story authority model (see planning/context_adequacy.py).
        # Observability only in this pass: real test fixtures (and, by
        # extension, real legacy/edge production packets) legitimately omit
        # several of these categories today (e.g. current_act/current_scene
        # dict projections, speech_production_envelope on non-standard
        # geometry), so blocking here on first pass was found -- via the
        # full test suite, not guessed -- to be a false-positive risk rather
        # than a real safety net. context_adequacy.is_blocking is reported in
        # response_meta for every attempt; wiring an actual pre-LLM block is
        # deferred to a future batch once real production has been audited
        # against every MANDATORY category (see F14-B acceptance report).
        context_adequacy = evaluate_context_adequacy(packet, planner_payload)
        request = LLMGenerationRequest(
            messages=(
                LLMMessage(
                    role="system",
                    content=CLIP_SPEC_SYSTEM_PROMPT,
                ),
                LLMMessage(
                    role="user",
                    content=payload_parts.stable_prefix,
                ),
                LLMMessage(
                    role="user",
                    content=payload_parts.dynamic_suffix,
                ),
            ),
            json_schema=schema,
            # Clip proposals are bounded by the executable schema and normally
            # fit well below 1K tokens.  1536 is the production ceiling: it
            # leaves room for structured ending/dialogue data without paying
            # for the unused 4K server default.
            max_tokens=self.output_tokens,
            temperature=0.25,
            top_p=0.9,
            top_k=20,
            min_p=0.05,
            repeat_penalty=1.05,
            use_request_generation_params=True,
            structured_output_mode="json_schema",
        )

        attempts: list[PlanningAttempt] = []
        repair_history: list[dict[str, Any]] = []
        last_error: Exception | None = None
        dialogue_fit_repair_attempted = False
        arc_underfill_repair_evidence: dict[str, Any] | None = None
        current_request = request
        response_content = ""
        # LF2-R4T-F14-A: instrumentation only. Repair-request construction
        # happens at the end of one loop iteration but only affects the
        # *next* call's latency, so its duration is carried forward and
        # attached to the following attempt's stage_timings_ms rather than
        # timed out of order.
        repair_construction_ms_pending = 0

        initial_planning_attempts = 0
        content_repair_attempts = 0
        output_truncation_retries = 0
        max_truncation_retries = 1
        first_attempt_spec: ClipSpec | None = None
        # B2-R1E: whether the repair round about to be parsed was explicitly
        # authorized (by the critique that produced its request) to change
        # present_subject_keys, and the presence baseline that round is
        # judged against. Updated after every accepted round so a later
        # unrelated round preserves the most recent presence-authoritative
        # value, not a stale first-attempt one.
        presence_repair_authorized_pending = False
        presence_baseline: tuple[str, ...] | None = None
        pending_repair_reason_codes: list[str] = []
        first_attempt_usage: dict[str, Any] | None = None

        def _try_temporal_packing_fallback(
            candidate_attempts: list[PlanningAttempt],
        ) -> ClipSpec | None:
            """Batch K: deterministic, content-preserving temporal packing
            for a genuine dialogue-timing overflow.

            This is the *primary* recovery path for real overflow (real
            ``TIMING_DENSITY: BLOCK``), tried before any LLM repair round is
            spent. It selects the largest semantically coherent feasible
            prefix of the proposed dialogue and hands the remainder to the
            candidate layer as an explicit continuation obligation -- it
            never asks an LLM to shrink/reword the content itself.  LLM
            bounded repair remains reserved for genuine schema/semantic/
            speaker-binding/story-contract issues (see ``plan()`` docstring
            notes below).
            """

            for attempt in reversed(candidate_attempts):
                timing = attempt.validation.get("dialogue_timing_budget")
                if not isinstance(timing, dict) or timing.get("status") != "BLOCK":
                    continue
                if not _timing_density_blocking_eligible_for_split(
                    attempt.validation.get("stages")
                ):
                    break
                if not attempt.clip_spec:
                    break
                try:
                    from h3_studio.production.candidate_generation import (
                        _base_clip_spec_payload,
                    )
                    from h3_studio.production.speech_contract import (
                        build_dialogue_split_plan,
                    )

                    split_spec = ClipSpec.model_validate(
                        _base_clip_spec_payload(attempt.clip_spec)
                    )
                    split_plan = build_dialogue_split_plan(
                        split_spec,
                        effective_new_footage_sec=float(timing["effective_new_footage_sec"]),
                    )
                    restored = ensure_planned_ending_state(split_spec, packet)
                    assert_speech_requirement_satisfied(
                        is_silent=restored.is_silent,
                        requirement=_packet_speech_requirement(packet),
                    )
                    object.__setattr__(restored, "_quality_report", attempt.validation)
                    object.__setattr__(
                        restored,
                        "_repair_history",
                        [item.as_dict() for item in candidate_attempts],
                    )
                    object.__setattr__(
                        restored, "_dialogue_split_plan", split_plan.model_dump(mode="json")
                    )
                    object.__setattr__(restored, "_plan_compile_pass", True)
                    self.last_planning_evidence = {
                        "packet": packet.model_dump(mode="json"),
                        "planner_input": planner_payload,
                        "attempts": [item.as_dict() for item in candidate_attempts],
                        "planner_cache": self.context_cache.stats(),
                        "status": "DIALOGUE_CONTINUATION_REQUIRED",
                        "effective_dialogue_mode": "ORDINARY_DIALOGUE",
                        "raw_model_dialogue_mode": attempt.raw_dialogue_mode,
                        "dialogue_mode_source": attempt.dialogue_mode_source,
                        "dialogue_arc_proposal_dropped": attempt.dialogue_arc_proposal_dropped,
                        "dialogue_split_plan": split_plan.model_dump(mode="json"),
                        "first_pass_timing_valid": False,
                        "first_pass_schema_valid": True,
                        "first_pass_fully_valid": False,
                        "plan_compile_pass": True,
                        "initial_planning_attempts": initial_planning_attempts,
                        "content_repair_attempts": content_repair_attempts,
                        "output_truncation_retries": output_truncation_retries,
                        "temporal_packing_applied": True,
                        "content_repair_required": False,
                    }
                    return restored
                except (TypeError, ValueError, KeyError):
                    break
            return None

        for attempt_number in range(1, self.max_repairs + 3 + max_truncation_retries):
            started = time.perf_counter()
            try:
                try:
                    response = await self.provider.generate(current_request)
                    response_content = response.content
                except LLMProviderResponseError as provider_exc:
                    # Some llama-server builds accept the JSON schema on the
                    # initial call but reject it on a short repair call. A
                    # single JSON-object fallback keeps the repair bounded;
                    # the strict Pydantic compiler remains the final gate.
                    if attempt_number > 1 and _is_schema_unsupported(provider_exc):
                        current_request = current_request.model_copy(
                            update={
                                "json_schema": None,
                                "structured_output_mode": "json_object",
                            }
                        )
                        response = await self.provider.generate(current_request)
                        response_content = response.content
                    else:
                        raise
                latency_ms = round((time.perf_counter() - started) * 1000)
                usage = dict(response.usage)
                response_meta = {
                    "model": response.model,
                    "finish_reason": response.finish_reason,
                    # LF2-R4T-F14-A: "usage" is the real llama.cpp tokenizer
                    # count (REAL_TOKENIZER_COUNT: prompt_tokens/
                    # completion_tokens/total_tokens/cached_tokens when the
                    # server returns them). Every *_tokens_estimate field
                    # below/elsewhere in this dict is len(text)//4, labeled
                    # APPROXIMATION -- never present the two as equivalent.
                    "usage": usage,
                    "token_measurement_methodology": {
                        "usage": "REAL_TOKENIZER_COUNT",
                        "planner_input_tokens_estimate": "APPROXIMATION",
                        "stable_prefix_tokens_estimate": "APPROXIMATION",
                        "dynamic_suffix_tokens_estimate": "APPROXIMATION",
                    },
                    "latency_ms": latency_ms,
                    "response_chars": len(response.content),
                    "structured_schema": current_request.json_schema is not None,
                    "planner_input_tokens_estimate": max(1, len(planner_payload_json) // 4),
                    "planner_input_bytes": len(planner_payload_json.encode("utf-8")),
                    "planner_input_sha256": hashlib.sha256(
                        planner_payload_json.encode("utf-8")
                    ).hexdigest(),
                    "planner_cache": {
                        **self.context_cache.stats(),
                        "stable_prefix_sha256": hashlib.sha256(
                            payload_parts.stable_prefix.encode("utf-8")
                        ).hexdigest(),
                        "dynamic_suffix_sha256": hashlib.sha256(
                            payload_parts.dynamic_suffix.encode("utf-8")
                        ).hexdigest(),
                        "stable_prefix_tokens_estimate": payload_parts.stable_tokens_estimate,
                        "dynamic_suffix_tokens_estimate": payload_parts.dynamic_tokens_estimate,
                    },
                }
                response_meta.update(_request_metrics(current_request))

                is_initial_attempt = (content_repair_attempts == 0 and first_attempt_spec is None)
                if is_initial_attempt and initial_planning_attempts == 0:
                    initial_planning_attempts = 1

                if response.finish_reason == "length":
                    evidence = PlanningAttempt(
                        attempt=attempt_number,
                        phase="INITIAL" if is_initial_attempt else "REPAIR",
                        status="TRUNCATED",
                        response=response_meta,
                        clip_spec=None,
                        validation={
                            "passed": False,
                            "stages": {
                                "SCHEMA": {
                                    "status": "BLOCKING",
                                    "issues": ["LLM output truncated due to token limits"],
                                }
                            },
                        },
                        failure_category="MODEL_TRANSIENT",
                    )
                    attempts.append(evidence)
                    repair_history.append(evidence.as_dict())
                    if output_truncation_retries < max_truncation_retries:
                        output_truncation_retries += 1
                        current_max = current_request.max_tokens or 1536
                        current_request = current_request.model_copy(
                            update={"max_tokens": min(3072, current_max + 1024)}
                        )
                        continue

                    # Truncation retry exhausted. If an earlier attempt produced a spec, allow fallback.
                    has_earlier_spec = any(a.clip_spec is not None for a in attempts)
                    if has_earlier_spec:
                        last_error = PlanningServiceError("LLM response was truncated due to output length limits")
                        break

                    self.last_planning_evidence = {
                        "packet": packet.model_dump(mode="json"),
                        "planner_input": planner_payload,
                        "attempts": [item.as_dict() for item in attempts],
                        "planner_cache": self.context_cache.stats(),
                        "status": "FAILED",
                        "error_code": "LLM_OUTPUT_TRUNCATED",
                        "initial_planning_attempts": initial_planning_attempts,
                        "content_repair_attempts": content_repair_attempts,
                        "output_truncation_retries": output_truncation_retries,
                        "plan_compile_pass": False,
                    }
                    raise PlanningServiceError(
                        "LLM response was truncated due to output length limits",
                        evidence=self.last_planning_evidence,
                    )

                # LF2-R4T-F14-A: instrumentation only -- these timers measure
                # existing stages, they do not change parsing/validation logic.
                parse_compile_started = time.perf_counter()
                spec = ensure_planned_ending_state(
                    _parse_and_compile_clip_proposal(response.content, packet), packet
                )
                parse_compile_ms = round((time.perf_counter() - parse_compile_started) * 1000)

                # Preserve locked fields across bounded repair
                presence_round_diagnostics: dict[str, Any] | None = None
                if first_attempt_spec is not None:
                    spec, presence_round_diagnostics = _preserve_locked_repair_fields(
                        spec,
                        original_spec=first_attempt_spec,
                        presence_baseline=presence_baseline,
                        presence_repair_authorized=presence_repair_authorized_pending,
                    )
                    presence_baseline = tuple(
                        presence_round_diagnostics["effective_present_subject_keys"]
                    )
                else:
                    presence_baseline = tuple(spec.present_subject_keys)

                # Deterministic pre-validation normalization
                spec = _deterministic_pre_validation_normalization(spec, packet)

                if first_attempt_spec is None:
                    first_attempt_spec = spec
                    first_attempt_usage = usage

                envelope = packet.speech_production_envelope or {}
                effective_footage = envelope.get("effective_new_footage_sec")
                validate_started = time.perf_counter()
                report = validate_clip_quality(
                    spec,
                    packet,
                    effective_new_footage_sec=(
                        float(effective_footage)
                        if isinstance(effective_footage, (int, float))
                        else None
                    ),
                )
                validation = _quality_report(report)
                operating_point = None
                story_requirement = None
                envelope_enforces_operating_point = (
                    envelope.get("operating_envelope_policy_version")
                    == SPEECH_OPERATING_ENVELOPE_POLICY_VERSION
                )
                if effective_footage is not None:
                    timing_budget = build_dialogue_timing_budget(
                        spec, effective_new_footage_sec=float(effective_footage)
                    )
                    validation["dialogue_timing_budget"] = timing_budget.model_dump(mode="json")
                    occupancy_policy_class = classify_speech_occupancy_policy(
                        (packet.beat_execution_plan or {})
                        .get("current_scheduled_unit", {})
                        .get("dramatic_role")
                    )
                    operating_point = (
                        evaluate_speech_operating_point(
                            spec,
                            timing_budget=timing_budget,
                            occupancy_policy_class=occupancy_policy_class,
                        )
                        if envelope_enforces_operating_point
                        else None
                    )
                    if operating_point is not None:
                        validation["speech_operating_point"] = operating_point.model_dump(
                            mode="json"
                        )
                    story_requirement = evaluate_story_requirement_completeness(
                        spec, beat_execution_plan=packet.beat_execution_plan
                    )
                    validation["story_requirement_completeness"] = (
                        story_requirement.model_dump(mode="json")
                    )
                validate_ms = round((time.perf_counter() - validate_started) * 1000)
                critique = None
                if not report.passed:
                    critique = _build_clip_critique(report)
                response_meta["stage_timings_ms"] = {
                    "context_assembly": context_assembly_ms,
                    "parse_and_compile": parse_compile_ms,
                    "quality_validation": validate_ms,
                    "repair_construction_previous_attempt": repair_construction_ms_pending,
                }
                response_meta["context_adequacy"] = context_adequacy.to_dict()
                repair_construction_ms_pending = 0
                if presence_round_diagnostics is not None:
                    presence_round_diagnostics = {
                        "round": attempt_number,
                        "reason_codes": pending_repair_reason_codes,
                        **presence_round_diagnostics,
                    }
                evidence = PlanningAttempt(
                    attempt=attempt_number,
                    phase="INITIAL" if is_initial_attempt else "REPAIR",
                    status="PASS" if report.passed else "FAIL",
                    response=response_meta,
                    clip_spec=spec.model_dump(mode="json"),
                    validation=validation,
                    critique=critique,
                    failure_category=None if report.passed else "SEMANTIC_CONSTRAINT_FAILURE",
                    presence_diagnostics=presence_round_diagnostics,
                    raw_dialogue_mode=getattr(spec, "_dialogue_mode", None),
                    dialogue_mode_source=getattr(spec, "_dialogue_mode_source", None),
                    dialogue_arc_proposal_dropped=bool(
                        getattr(spec, "_dialogue_arc_proposal_dropped", False)
                    ),
                )
                attempts.append(evidence)
                repair_history.append(evidence.as_dict())
                if report.passed:
                    object.__setattr__(spec, "_quality_report", validation)
                    object.__setattr__(spec, "_repair_history", repair_history)
                    object.__setattr__(spec, "_plan_compile_pass", True)
                    operating_point_blocks = operating_point is not None and operating_point.decision in {
                        "REPLAN_REQUIRED",
                        "QUALIFICATION_ONLY",
                    }
                    story_requirement_blocks = (
                        story_requirement is not None
                        and story_requirement.decision == "REPLAN_REQUIRED"
                    )
                    if operating_point_blocks or story_requirement_blocks:
                        if operating_point_blocks and operating_point is not None:
                            block_reason_code = operating_point.reason_code
                        elif story_requirement is not None:
                            block_reason_code = story_requirement.reason_code
                        else:
                            block_reason_code = "REPLAN_REQUIRED"
                        self.last_planning_evidence = {
                            "packet": packet.model_dump(mode="json"),
                            "planner_input": planner_payload,
                            "attempts": [item.as_dict() for item in attempts],
                            "planner_cache": self.context_cache.stats(),
                            "status": "REPLAN_REQUIRED",
                            "error_code": block_reason_code,
                            "speech_operating_point": (
                                operating_point.model_dump(mode="json")
                                if operating_point is not None
                                else None
                            ),
                            "story_requirement_completeness": (
                                story_requirement.model_dump(mode="json")
                                if story_requirement is not None
                                else None
                            ),
                        }
                        raise PlanningServiceError(
                            f"REPLAN_REQUIRED: {block_reason_code}",
                            evidence=self.last_planning_evidence,
                        )
                    arc_evidence = self._attach_dialogue_arc_plan_if_valid(
                        spec, packet, effective_footage=effective_footage
                    )
                    if (
                        getattr(spec, "_dialogue_mode", None) == "MULTI_TURN_ARC"
                        and isinstance(arc_evidence, dict)
                        and arc_evidence.get("status")
                        in ("ARC_DEMOTED_SINGLE_CLIP", "ARC_SINGLE_CLIP_DEMOTION_NOT_LOSSLESS")
                        and isinstance(effective_footage, (int, float))
                    ):
                        underfill_result = await self._attempt_arc_underfill_repair(
                            spec, packet, effective_footage=float(effective_footage)
                        )
                        arc_underfill_repair_evidence = {
                            "status": underfill_result["status"],
                            **{
                                key: value
                                for key, value in underfill_result.items()
                                if key not in ("status", "spec")
                            },
                        }
                        if underfill_result["status"] == "SUCCESS":
                            spec = underfill_result["spec"]
                            arc_evidence = underfill_result["arc_evidence"]
                            object.__setattr__(spec, "_quality_report", validation)
                            object.__setattr__(spec, "_repair_history", repair_history)
                            object.__setattr__(spec, "_plan_compile_pass", True)

                    raw_dialogue_mode = getattr(spec, "_dialogue_mode", None)
                    dialogue_mode_source = getattr(spec, "_dialogue_mode_source", None)
                    dialogue_arc_proposal_dropped = bool(
                        getattr(spec, "_dialogue_arc_proposal_dropped", False)
                    )
                    effective_dialogue_mode = raw_dialogue_mode
                    if arc_evidence is not None and arc_evidence.get("status") in (
                        "ARC_DEMOTED_SINGLE_CLIP",
                        "ARC_SINGLE_CLIP_DEMOTION_NOT_LOSSLESS",
                        "DISCARDED",
                    ):
                        effective_dialogue_mode = "ORDINARY_DIALOGUE"

                    first_att = attempts[0]
                    first_pass_fully_valid = (first_att.status == "PASS")
                    first_pass_schema_valid = False
                    first_pass_timing_valid = False
                    if first_att.validation and isinstance(first_att.validation, dict):
                        stages = first_att.validation.get("stages", {})
                        first_pass_schema_valid = (stages.get("SCHEMA", {}).get("status") == "PASS")
                        timing_status = stages.get("TIMING_DENSITY", {}).get("status")
                        timing_budget_status = first_att.validation.get("dialogue_timing_budget", {}).get("status")
                        first_pass_timing_valid = (timing_status == "PASS" and timing_budget_status != "BLOCK")

                    self.last_planning_evidence = {
                        "packet": packet.model_dump(mode="json"),
                        "planner_input": planner_payload,
                        "attempts": [item.as_dict() for item in attempts],
                        "planner_cache": self.context_cache.stats(),
                        "status": "SUCCEEDED",
                        "raw_model_dialogue_mode": raw_dialogue_mode,
                        "dialogue_mode_source": dialogue_mode_source,
                        "effective_dialogue_mode": effective_dialogue_mode,
                        "dialogue_arc_proposal_dropped": dialogue_arc_proposal_dropped,
                        "stage_b_first_attempt_passed": attempts[0].status == "PASS",
                        "first_pass_timing_valid": first_pass_timing_valid,
                        "first_pass_schema_valid": first_pass_schema_valid,
                        "first_pass_fully_valid": first_pass_fully_valid,
                        "plan_compile_pass": True,
                        "initial_planning_attempts": initial_planning_attempts,
                        "content_repair_attempts": content_repair_attempts,
                        "output_truncation_retries": output_truncation_retries,
                        "temporal_packing_applied": False,
                        "content_repair_required": content_repair_attempts > 0,
                        **({"dialogue_arc_evidence": arc_evidence} if arc_evidence else {}),
                        **(
                            {"arc_underfill_repair": arc_underfill_repair_evidence}
                            if arc_underfill_repair_evidence is not None
                            else {}
                        ),
                    }
                    return spec
                last_error = ValueError("ClipSpec failed deterministic validation")
                # Batch K: for a genuine dialogue-timing overflow, try
                # deterministic content-preserving temporal packing *before*
                # spending a bounded-repair LLM round asking the model to
                # shrink/reword the content. LLM repair stays reserved for
                # schema/semantic/speaker-binding/story-contract issues.
                if is_initial_attempt:
                    packed = _try_temporal_packing_fallback(attempts)
                    if packed is not None:
                        return packed
                if content_repair_attempts >= self.max_repairs:
                    break
                has_dialogue_fit_error = _is_dialogue_fit_only_critique(critique or {})
                if has_dialogue_fit_error and dialogue_fit_repair_attempted:
                    break
                if has_dialogue_fit_error:
                    dialogue_fit_repair_attempted = True
                content_repair_attempts += 1
                repair_construction_started = time.perf_counter()
                orig_completion = (
                    first_attempt_usage.get("completion_tokens")
                    if isinstance(first_attempt_usage, dict)
                    else (usage.get("completion_tokens") if isinstance(usage, dict) else None)
                )
                current_request = _repair_request_with_critique(
                    original_spec=spec,
                    critique=critique or {"issues": []},
                    packet=packet,
                    original_completion_tokens=orig_completion,
                )
                repair_construction_ms_pending = round(
                    (time.perf_counter() - repair_construction_started) * 1000
                )
                # B2-R1E: authorize the UPCOMING round to change
                # present_subject_keys only when THIS round's own critique
                # actually flagged a presence-consistency contradiction --
                # never a blanket "any repair may touch presence" allowance.
                pending_repair_reason_codes = sorted(
                    {str(issue.get("stage", "")) for issue in (critique or {}).get("issues", [])}
                )
                presence_repair_authorized_pending = "PRESENCE_CONSISTENCY" in pending_repair_reason_codes
            except PlanningServiceError:
                raise
            except Exception as exc:
                last_error = exc
                response_meta = {
                    "latency_ms": round((time.perf_counter() - started) * 1000),
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:1000],
                    "structured_schema": current_request.json_schema is not None,
                    **_request_metrics(current_request),
                }
                provider_evidence = getattr(exc, "evidence", None)
                if isinstance(provider_evidence, dict):
                    response_meta["provider_evidence"] = provider_evidence
                failed_attempt = PlanningAttempt(
                    attempt=attempt_number,
                    phase="INITIAL" if (content_repair_attempts == 0 and first_attempt_spec is None) else "REPAIR",
                    status="FAIL",
                    response=response_meta,
                    validation={"passed": False, "error": str(exc)[:1000]},
                    failure_category=_classify_failure(exc),
                )
                attempts.append(failed_attempt)
                repair_history.append(failed_attempt.as_dict())
                # A repair request is already the bounded recovery attempt.
                # Never append another copy of the initial planner context to
                # a failed repair; persist the evidence and let the durable
                # command retry from a fresh initial plan.
                if content_repair_attempts >= self.max_repairs or attempt_number > 1:
                    break
                content_repair_attempts += 1
                current_request = _retry_request_after_invalid_response(
                    request, response_content=response_content, error=exc
                )

        self.last_planning_evidence = {
            "packet": packet.model_dump(mode="json"),
            "planner_input": planner_payload,
            "attempts": [item.as_dict() for item in attempts],
            "planner_cache": self.context_cache.stats(),
            "status": "FAILED",
            "error": str(last_error)[:1000] if last_error else "unknown planning error",
            "initial_planning_attempts": initial_planning_attempts,
            "content_repair_attempts": content_repair_attempts,
            "output_truncation_retries": output_truncation_retries,
            "plan_compile_pass": False,
        }
        if attempts and attempts[-1].status == "TRUNCATED":
            self.last_planning_evidence["error_code"] = "LLM_OUTPUT_TRUNCATED"
        # An over-budget dialogue is a production-shape problem, not a reason
        # to discard an otherwise valid dramatic proposal.  This is a safety
        # net (the primary attempt already happens right after the initial
        # attempt, above) in case a later repair round is the one that first
        # reveals a real, split-eligible overflow.
        packed = _try_temporal_packing_fallback(attempts)
        if packed is not None:
            return packed
        raise PlanningServiceError(
            f"REPLAN_REQUIRED: LLM response could not be validated: {last_error!s}",
            evidence=self.last_planning_evidence,
        ) from last_error

    async def _select_dialogue_mode(
        self, packet: StoryPacket, creative_direction: str
    ) -> tuple[DialogueModeDecision, dict[str, Any]]:
        """LF2-R4T-F14-Q2P Stage A: one small, unretried classification call.

        No repair loop here by design (sec.8/9 authorization) -- a
        technical/schema failure is handled by ``plan_two_stage``'s single
        bounded fallback to the proven single-stage ``plan()`` path, and a
        validly-chosen-but-unpopular mode is never treated as a failure to
        retry or override.
        """
        envelope = build_dialogue_mode_envelope(packet, creative_direction)
        schema = build_dialogue_mode_selector_schema(envelope.allowed_modes)
        request = LLMGenerationRequest(
            messages=(
                LLMMessage(role="system", content=DIALOGUE_MODE_SELECTION_SYSTEM_PROMPT),
                LLMMessage(role="user", content=stable_planner_json(envelope.model_dump(mode="json"))),
            ),
            json_schema=schema,
            max_tokens=128,
            temperature=0.25,
            top_p=0.9,
            use_request_generation_params=True,
            structured_output_mode="json_schema",
        )
        started = time.perf_counter()
        response = await self.provider.generate(request)
        latency_ms = round((time.perf_counter() - started) * 1000)
        payload = _decode_json_object(response.content)
        if not isinstance(payload, dict):
            raise TypeError("DialogueModeDecision response must be a JSON object")
        decision = DialogueModeDecision.model_validate(payload)
        if decision.dialogue_mode not in envelope.allowed_modes:
            # Defense-in-depth beyond the schema enum -- should be
            # unreachable given the schema already constrains this.
            raise ValueError("STAGE_A_MODE_OUTSIDE_ALLOWED_MODES")
        if (
            envelope.speech_requirement is SpeechRequirement.REQUIRED
            and decision.dialogue_mode == "NO_DIALOGUE"
        ):
            raise SpeechAuthorityViolation("SPEECH_REQUIREMENT_REQUIRED_NO_DIALOGUE")
        if (
            envelope.speech_requirement is SpeechRequirement.FORBIDDEN
            and decision.dialogue_mode != "NO_DIALOGUE"
        ):
            raise SpeechAuthorityViolation("SPEECH_REQUIREMENT_FORBIDS_DIALOGUE")
        evidence = {
            "envelope": envelope.model_dump(mode="json"),
            "allowed_modes": list(envelope.allowed_modes),
            "decision": decision.model_dump(mode="json"),
            "latency_ms": latency_ms,
            "usage": dict(response.usage),
            **_request_metrics(request),
        }
        return decision, evidence

    async def plan_two_stage(self, packet: StoryPacket, creative_direction: str = "") -> ClipSpec:
        """LF2-R4T-F14-Q2P: Stage A (mode-only) then Stage B (mode-specific
        full creative generation). Experimental -- not wired into any
        production entry point; only the A/B benchmark harness calls this
        today. See ``plan()`` for the single-stage baseline this is compared
        against.
        """
        try:
            decision, stage_a_evidence = await self._select_dialogue_mode(packet, creative_direction)
        except SpeechAuthorityViolation:
            # LF2-R4T-F15-G: a genuine SpeechRequirement violation is an
            # authority failure, never a technical/schema failure. It must
            # never be silently reinterpreted as "try again unconstrained" --
            # the single-stage fallback below has no dialogue_mode_override,
            # so it could otherwise still choose the forbidden mode. Let it
            # propagate so the caller sees the real failure.
            raise
        except Exception as exc:
            # sec.8: at most ONE bounded fallback to the proven single-stage
            # path on a Stage-A TECHNICAL/schema failure. This never fires
            # for a validly-chosen-but-unpopular mode (sec.9) -- only an
            # exception from the provider call, JSON decode, or Pydantic
            # validation reaches here.
            spec = await self.plan(packet, creative_direction)
            self.last_planning_evidence["architecture"] = "TWO_STAGE_FALLBACK_SINGLE_STAGE"
            self.last_planning_evidence["mode_selector_failure_count"] = 1
            self.last_planning_evidence["mode_selector_single_stage_fallback_count"] = 1
            self.last_planning_evidence["mode_selector_fallback_success_count"] = 1
            self.last_planning_evidence["mode_selector_fallback_reason"] = f"{type(exc).__name__}: {exc}"[:500]
            return spec
        def _attach_stage_a_evidence(stage_b_echo: str | None) -> None:
            # LF2-R4T-F14-Q2P sec.5: Stage A's choice is the real raw mode
            # selection -- Stage B only ever echoes a fixed enum, so it must
            # never be reported as RAW_MODEL_DIALOGUE_MODE. Attached on both
            # success and failure so this evidence survives a Stage B
            # failure too.
            self.last_planning_evidence["architecture"] = "TWO_STAGE"
            self.last_planning_evidence["stage_a"] = stage_a_evidence
            self.last_planning_evidence["stage_a_dialogue_mode"] = decision.dialogue_mode
            self.last_planning_evidence["stage_a_mode_source"] = "MODEL_EXPLICIT"
            self.last_planning_evidence["stage_a_planning_reason_code"] = decision.planning_reason_code
            self.last_planning_evidence["stage_b_dialogue_mode_echo"] = stage_b_echo
            self.last_planning_evidence["mode_selector_failure_count"] = 0
            self.last_planning_evidence["mode_selector_single_stage_fallback_count"] = 0
            self.last_planning_evidence["mode_selector_fallback_success_count"] = 0

        try:
            spec = await self.plan(
                packet, creative_direction, dialogue_mode_override=decision.dialogue_mode
            )
        except Exception:
            _attach_stage_a_evidence(None)
            raise
        _attach_stage_a_evidence(getattr(spec, "_dialogue_mode", None))
        return spec

    @staticmethod
    def _attach_dialogue_arc_plan_if_valid(
        spec: ClipSpec, packet: StoryPacket, *, effective_footage: object
    ) -> dict[str, Any] | None:
        """LF2-R4T-F14-D2: when the LLM populated dialogue_arc_proposal on a
        SUCCESSFULLY validated Clip, segment it and run deterministic
        structural validation (backend authority -- sec.22, never the LLM's
        own say-so). A structurally invalid proposal is discarded silently
        here: it must never block the otherwise-valid single Clip this
        proposal already produced, and it is never treated as a repair
        failure. Only a structurally valid arc gets attached as
        ``spec._dialogue_arc_plan``, mirroring exactly how D1 attaches
        ``_dialogue_split_plan`` for its reactive (over-budget-line) trigger
        -- this is the proactive (LLM-chosen-upfront) trigger.
        """
        raw = getattr(spec, "_dialogue_arc_proposal", None)
        if not isinstance(raw, dict) or not isinstance(effective_footage, (int, float)):
            return None
        try:
            from h3_studio.production.dialogue_arc import (
                LLMDialogueArcProposal,
                build_dialogue_arc_plan,
                validate_dialogue_arc_structure,
            )

            proposal = LLMDialogueArcProposal.model_validate(raw)
            proposal, normalization = PlanningService._normalize_dialogue_arc_participants(
                proposal, packet
            )
            beat_id = str((packet.beat_execution_plan or {}).get("beat_id") or "")
            arc_plan = build_dialogue_arc_plan(
                continuation_id=str(uuid.uuid4()),
                beat_id=beat_id,
                participants=proposal.participants,
                turns=proposal.turns,
                must_complete_points=proposal.must_complete_points,
                optional_points=proposal.optional_points,
                emotional_progression=proposal.emotional_progression,
                relationship_progression=proposal.relationship_progression,
                completion_condition=proposal.completion_condition,
                effective_new_footage_sec=float(effective_footage),
            )
        except (TypeError, ValueError, KeyError):
            return {"status": "DISCARDED", "reason": "DIALOGUE_ARC_PROPOSAL_UNPARSEABLE"}
        errors = validate_dialogue_arc_structure(arc_plan)
        if errors:
            return {"status": "DISCARDED", "reason": "; ".join(errors)}
        # LF2-R4T-F14-Q2 sec.10/18: a DialogueArc is specifically the
        # multi-speaker, multi-Clip exchange mechanism. A structurally valid
        # arc that collapses to one real speaker was never a genuine
        # exchange -- reject it rather than materializing a durable
        # single-speaker "Arc" (that shape belongs to ordinary dialogue + D1
        # continuation, never DialogueArc). This never discards the Clip
        # itself: dialogue_turns already independently carries this Clip's
        # authored lines.
        distinct_speakers = {turn.speaker_key for turn in arc_plan.turns}
        if len(distinct_speakers) < 2:
            return {"status": "DISCARDED", "reason": "DIALOGUE_ARC_SINGLE_SPEAKER_NOT_EXCHANGE"}
        # A one-Clip Arc is not a continuation obligation.  Preserve the
        # historical underfill-repair signal here so the bounded repair can
        # expand a genuinely underfilled exchange.  Multi-Clip Arcs retain
        # the complete durable authority below; their current Clip remains
        # only the segment assigned to it.
        if arc_plan.segment_count == 1:
            return {
                "status": PlanningService._single_clip_arc_demotion_status(spec, arc_plan),
                "segment_count": 1,
            }
        object.__setattr__(spec, "_dialogue_arc_plan", arc_plan.model_dump(mode="json"))
        evidence: dict[str, Any] = {
            "status": "ACCEPTED",
            "continuation_id": arc_plan.continuation_id,
            "segment_count": arc_plan.segment_count,
        }
        if normalization is not None:
            evidence["participant_normalization"] = normalization
        return evidence

    @staticmethod
    def _single_clip_arc_demotion_status(spec: ClipSpec, arc_plan: Any) -> str:
        """LF2-R4T-F14-Q2 sec.10: an Arc that fits entirely in the current
        Clip is only ever collapsed to ordinary dialogue when doing so is
        PROVABLY lossless -- the single materialized segment's turns must
        exactly match ``spec.dialogue_turns`` in order, speaker and exact
        text (mandatory-point coverage is already guaranteed by
        ``validate_dialogue_arc_structure`` having passed). A mismatch is
        never silently reinterpreted as a clean demotion: the Clip still
        succeeds on its own already-valid dialogue_turns, but the arc content
        is reported as a demotion that could not be proven lossless rather
        than as an equivalent one.
        """
        segment_turns = arc_plan.segments[0].turns
        spec_turns = spec.dialogue_turns
        lossless = len(segment_turns) == len(spec_turns) and all(
            arc_turn.order == spec_turn.order
            and arc_turn.speaker_key == spec_turn.speaker_key
            and arc_turn.text.strip() == spec_turn.text.strip()
            for arc_turn, spec_turn in zip(segment_turns, spec_turns, strict=False)
        )
        return "ARC_DEMOTED_SINGLE_CLIP" if lossless else "ARC_SINGLE_CLIP_DEMOTION_NOT_LOSSLESS"

    @staticmethod
    def _normalize_dialogue_arc_participants(
        proposal: Any, packet: StoryPacket
    ) -> tuple[Any, dict[str, object] | None]:
        """Safely reconcile redundant participant metadata with arc turns.

        Turn speaker keys and declared participant keys must independently be
        known backend speaker identities.  Only then may a valid turn speaker
        omitted by the LLM from the redundant participants list be appended in
        first-turn order.  This never creates a binding or changes authority.
        """
        known = {str(key) for key in packet.valid_speakers}
        bindings = (packet.production_constraints or {}).get("speaker_bindings", [])
        known.update(str(item.get("speaker_key")) for item in bindings if item.get("speaker_key"))
        declared = tuple(proposal.participants)
        turn_speakers = tuple(turn.speaker_key for turn in proposal.turns)
        if any(key not in known for key in declared) or any(key not in known for key in turn_speakers):
            raise ValueError("DIALOGUE_ARC_UNKNOWN_SPEAKER")
        normalized: list[str] = []
        for key in (*declared, *turn_speakers):
            if key not in normalized:
                normalized.append(key)
        normalized_tuple = tuple(normalized)
        if normalized_tuple == declared:
            return proposal, None
        return proposal.model_copy(update={"participants": normalized_tuple}), {
            "code": "PARTICIPANT_NORMALIZATION_APPLIED",
            "declared_participants": list(declared),
            "turn_speakers": list(turn_speakers),
            "normalized_participants": list(normalized_tuple),
            "reason": "VALID_TURN_SPEAKER_OMITTED_OR_DUPLICATED",
        }

    async def _attempt_arc_underfill_repair(
        self, spec: ClipSpec, packet: StoryPacket, *, effective_footage: float
    ) -> dict[str, Any]:
        """LF2-R4T-F14-Q2P-R: ONE bounded repair for a structurally valid
        MULTI_TURN_ARC that fits one Clip (``segment_count <= 1``). Asks
        Qwen to realize the SAME already-planned exchange more fully --
        never a fresh replan, never new facts, never a participant/speaker
        change (the schema stays locked to MULTI_TURN_ARC with the same
        request-scoped speaker enum). Any failure at any stage returns a
        non-``SUCCESS`` status and the caller keeps the original,
        already-valid spec untouched -- this repair can only improve the
        outcome, never regress it.
        """
        from h3_studio.planning.quality_gate import validate_clip_quality

        raw_arc = getattr(spec, "_dialogue_arc_proposal", None)
        if not isinstance(raw_arc, dict):
            return {"status": "SKIPPED_NO_ARC_PROPOSAL"}
        content = stable_planner_json(
            {
                "underfilled_arc_proposal": raw_arc,
                "current_authority": {"valid_speakers": list(packet.valid_speakers)},
                "instruction": (
                    "This DialogueArc fits in one Clip. Expand it into a genuinely "
                    "multi-Clip exchange using only the same participants and the "
                    "same mandatory points."
                ),
            }
        )
        # LF2-R4T-F14-Q2P-R real-Qwen finding: reusing the full
        # build_llm_clip_schema(fixed_dialogue_mode="MULTI_TURN_ARC") shape
        # requires the model to ALSO faithfully reproduce every original
        # field (purpose/story_intent/style/continuity/camera/actions/audio/
        # ending_state/planned_ending_state -- up to ~1750 tokens of
        # boilerplate) inside the same bounded call as writing new expanded
        # dialogue. That combined task failed 0/25 times across two real-Qwen
        # runs (split between outright JSON parse failures and quality-gate
        # failures on the REPRODUCED fields, never the dialogue itself). This
        # minimal schema asks only for what must actually change; the
        # unchanged fields are merged in from the original spec afterward,
        # never re-generated.
        # LF2-R4T-F14-Q2P-R2: real-Qwen forensic evidence -- 7/7 observed
        # repair failures were the model filling dialogue_turns (this Clip's
        # own segment) with the same fully-expanded exchange it wrote into
        # dialogue_arc_proposal.turns, which then fails this one Clip's
        # speech-timing budget by construction. Bounding dialogue_turns to
        # its pre-repair size (only the arc proposal needs to grow) closes
        # this structurally. See schema_builder.build_arc_underfill_repair_schema.
        schema = build_arc_underfill_repair_schema(
            tuple(packet.valid_speakers), max_dialogue_turns=len(spec.dialogue_turns)
        )
        request = LLMGenerationRequest(
            messages=(
                LLMMessage(role="system", content=ARC_UNDERFILL_REPAIR_SYSTEM_PROMPT),
                LLMMessage(role="user", content=content),
            ),
            json_schema=schema,
            max_tokens=1536,
            temperature=0.2,
            top_p=0.9,
            use_request_generation_params=True,
            structured_output_mode="json_schema",
            cache_prompt=False,
        )
        started = time.perf_counter()
        try:
            response = await self.provider.generate(request)
        except Exception as exc:  # pragma: no cover - provider/network guard
            return {"status": "PROVIDER_ERROR", "error": f"{type(exc).__name__}: {exc}"[:500]}
        latency_ms = round((time.perf_counter() - started) * 1000)
        # LF2-R4T-F14-Q2P-R2: every branch below carries enough diagnostic
        # detail to build a real forensic table without a second real-Qwen
        # run -- Q2P-R's evidence only ever persisted the coarse status
        # string, which made three separate real-Qwen runs unable to
        # distinguish *why* the repair kept failing.
        raw_response_sha256 = hashlib.sha256(response.content.encode("utf-8")).hexdigest()
        try:
            delta = _decode_json_object(response.content)
            if not isinstance(delta, dict):
                raise TypeError("ARC_UNDERFILL_REPAIR response must be a JSON object")
            original_payload = _creative_clip_payload(spec)
            # planned_ending_state's speaker_boundary (first/last speaker at
            # the Clip boundary) was derived from the ORIGINAL dialogue_turns
            # -- carrying it over unchanged while replacing dialogue_turns
            # produces a stale ENDING_STATE_SPEAKER_CONTRADICTION against the
            # new content. Dropping it here lets ensure_planned_ending_state
            # (below) derive a fresh, consistent one from the new turns,
            # exactly as it already does for a normal first-pass compile.
            original_payload.pop("planned_ending_state", None)
            merged_payload = {
                **original_payload,
                "dialogue_mode": "MULTI_TURN_ARC",
                "dialogue_turns": delta["dialogue_turns"],
                "dialogue_arc_proposal": delta["dialogue_arc_proposal"],
            }
            new_spec = ensure_planned_ending_state(
                parse_and_compile_clip_proposal(merged_payload, packet), packet
            )
        except Exception as exc:
            return {
                "status": "PARSE_FAILED",
                "error": f"{type(exc).__name__}: {exc}"[:500],
                "latency_ms": latency_ms,
                "raw_response_content": response.content,
                "raw_response_sha256": raw_response_sha256,
            }
        report = validate_clip_quality(new_spec, packet, effective_new_footage_sec=effective_footage)
        if not report.passed:
            return {
                "status": "QUALITY_GATE_FAILED",
                "latency_ms": latency_ms,
                "quality_report": _quality_report(report),
                "raw_response_content": response.content,
                "raw_response_sha256": raw_response_sha256,
                "parsed_turn_count": len(new_spec.dialogue_turns),
                "parsed_arc_turn_count": len(delta.get("dialogue_arc_proposal", {}).get("turns", [])),
            }
        new_arc_evidence = self._attach_dialogue_arc_plan_if_valid(
            new_spec, packet, effective_footage=effective_footage
        )
        if not (isinstance(new_arc_evidence, dict) and new_arc_evidence.get("status") == "ACCEPTED"):
            return {
                "status": "STILL_UNDERFILLED_OR_INVALID",
                "arc_evidence": new_arc_evidence,
                "latency_ms": latency_ms,
                "raw_response_content": response.content,
                "raw_response_sha256": raw_response_sha256,
                "parsed_turn_count": len(new_spec.dialogue_turns),
                "parsed_arc_turn_count": len(delta.get("dialogue_arc_proposal", {}).get("turns", [])),
            }
        return {
            "status": "SUCCESS",
            "spec": new_spec,
            "arc_evidence": new_arc_evidence,
            "latency_ms": latency_ms,
            "usage": dict(response.usage),
            "raw_response_content": response.content,
            "raw_response_sha256": raw_response_sha256,
            "parsed_turn_count": len(new_spec.dialogue_turns),
            "parsed_arc_turn_count": len(delta.get("dialogue_arc_proposal", {}).get("turns", [])),
            **_request_metrics(request),
        }

    async def repair_clip_spec(
        self,
        spec: ClipSpec,
        critique: dict[str, object],
        *,
        human_feedback: str = "",
        speech_requirement: SpeechRequirement = SpeechRequirement.OPTIONAL,
    ) -> ClipSpec:
        """Produce one bounded, schema-validated repair of an existing ClipSpec.

        The original ClipSpec and critic report are context only.  The provider
        still returns data which must pass the same strict ClipSpec validator;
        no workflow, reference, latent, or runtime authority is accepted here.

        LF2-R4T-F15-G: ``speech_requirement`` is the caller's already-resolved
        Beat authority (never re-derived here from mutable state -- callers
        with real Beat context must resolve and pass it; callers with no
        Beat context at all, e.g. a standalone preview tool, may leave the
        default ``OPTIONAL``, which never blocks). This is the last
        executable-boundary path that previously had no SpeechRequirement
        enforcement at all.
        """
        request = LLMGenerationRequest(
            messages=(LLMMessage(role="system", content=REPAIR_SYSTEM_PROMPT),
                LLMMessage(role="user", content=stable_planner_json({
                    "invalid_clip_proposal": _creative_clip_payload(spec),
                    "original_clip_spec": _creative_clip_payload(spec),
                    "validator_errors": critique,
                    "repair_rules": [
                        "preserve dramatic purpose and continuity",
                        "remove story identity labels",
                        "do not change speaker bindings",
                        "do not add workflow, reference or latent fields",
                        "return one creative ClipSpec proposal only",
                    ],
                    "human_feedback": human_feedback[:4000],
                })),),
            json_schema=LLMClipProposal.model_json_schema(),
            # A full schema-shaped repair can exceed 768 tokens.  Keep one
            # bounded repair attempt, but give it the same safe output ceiling
            # as initial planning so it cannot be truncated mid-JSON.
            max_tokens=1536,
            temperature=0.1,
            top_p=0.9,
            use_request_generation_params=True,
            structured_output_mode="json_schema",
            cache_prompt=False,
        )
        try:
            try:
                response = await self.provider.generate(request)
            except LLMProviderResponseError as provider_exc:
                if _is_schema_unsupported(provider_exc):
                    response = await self.provider.generate(
                        request.model_copy(
                            update={
                                "json_schema": None,
                                "structured_output_mode": "json_object",
                            }
                        )
                    )
                else:
                    raise
            payload = _decode_json_object(response.content)
            if not isinstance(payload, dict):
                raise TypeError("ClipSpec repair response must be an object")
            # A repair is still compiled against the same packet authority.
            # The caller of this compatibility method does not have the full
            # packet, so legacy repair responses retain the old validated
            # shape -- but SpeechRequirement is still enforced (see the
            # explicit parameter above).
            repaired = ClipSpec.model_validate(payload)
            assert_speech_requirement_satisfied(
                is_silent=repaired.is_silent, requirement=speech_requirement
            )
            return repaired
        except (
            LLMProviderError,
            ValidationError,
            json.JSONDecodeError,
            TypeError,
            ValueError,
        ) as exc:
            evidence = getattr(exc, "evidence", None)
            raise PlanningServiceError(
                "LLM ClipSpec repair could not be validated",
                evidence={"error": str(exc)[:1000], "provider_evidence": evidence or {}},
            ) from exc

    async def propose_story_packet(
        self,
        context: dict[str, object],
        *,
        creative_direction: str = "",
    ) -> StoryPacket:
        """Generate the next StoryPacket from authoritative episode context."""

        schema = StoryPacket.model_json_schema()
        request = LLMGenerationRequest(
            messages=(
                LLMMessage(
                    role="system",
                    content=STORY_PACKET_SYSTEM_PROMPT,
                ),
                LLMMessage(
                    role="user",
                    content=json.dumps(
                        {"episode_context": context, "creative_direction": creative_direction},
                        ensure_ascii=False,
                    ),
                ),
            ),
            json_schema=schema,
        )
        last_error: Exception | None = None
        response_content = ""
        for attempt in range(self.max_repairs + 1):
            try:
                response = await self.provider.generate(request)
                response_content = response.content
                return _parse_story_packet(response.content)
            except (
                LLMProviderError,
                ValidationError,
                json.JSONDecodeError,
                TypeError,
                ValueError,
            ) as exc:
                last_error = exc
                import logging

                logger = logging.getLogger("h3_studio.planning.service")
                logger.error(
                    "[STORY_PACKET_BUILD] Attempt %s failed validation. Error: %s. Content: %s",
                    attempt,
                    exc,
                    response_content,
                )
                if attempt >= self.max_repairs:
                    break
                request = _repair_request(request, response_content=response_content)
        raise PlanningServiceError(
            f"LLM response could not be validated as StoryPacket: {last_error}"
        ) from last_error

    async def propose_structured(
        self,
        schema_model: type[BaseModel],
        context: dict[str, object],
        *,
        instruction: str,
        max_tokens: int = 4096,
    ) -> dict[str, Any]:
        """Generate and validate a non-executable hierarchy proposal."""

        request = LLMGenerationRequest(
            messages=(
                LLMMessage(role="system", content=instruction),
                LLMMessage(role="user", content=json.dumps(context, ensure_ascii=False)),
            ),
            max_tokens=max_tokens,
            json_schema=schema_model.model_json_schema(),
        )
        last_error: Exception | None = None
        response_content = ""
        for attempt in range(self.max_repairs + 1):
            try:
                response = await self.provider.generate(request)
                response_content = response.content
                payload = _decode_json_object(response.content)
                if not isinstance(payload, dict):
                    raise TypeError("structured response must be an object")
                return schema_model.model_validate(payload).model_dump(mode="json")
            except (
                LLMProviderError,
                ValidationError,
                json.JSONDecodeError,
                TypeError,
                ValueError,
            ) as exc:
                last_error = exc
                if attempt >= self.max_repairs:
                    break
                request = _repair_request(request, response_content=response_content)
        raise PlanningServiceError(
            f"LLM structured hierarchy proposal was invalid: {last_error}"
        ) from last_error

    def preview(self, spec: ClipSpec) -> tuple[str, str]:
        return self.prompt_master.version, self.prompt_master.format(spec)


def _parse_clip_spec(content: str) -> ClipSpec:
    payload = _decode_json_object(content)
    if not isinstance(payload, dict):
        raise TypeError("ClipSpec response must be a JSON object")
    return ClipSpec.model_validate(payload)


def _parse_and_compile_clip_proposal(content: str, packet: StoryPacket) -> ClipSpec:
    payload = _decode_json_object(content)
    if not isinstance(payload, dict):
        raise TypeError("Clip proposal response must be a JSON object")
    return parse_and_compile_clip_proposal(payload, packet)


def _parse_story_packet(content: str) -> StoryPacket:
    payload = _decode_json_object(content)
    if not isinstance(payload, dict):
        raise TypeError("StoryPacket response must be a JSON object")
    return StoryPacket.model_validate(payload)


def _decode_json_object(content: str) -> object:
    candidate = content.strip()
    if "<think>" in candidate and "</think>" in candidate:
        candidate = candidate.split("</think>", 1)[1].strip()
    if candidate.startswith("```"):
        candidate = candidate.removeprefix("```").removeprefix("json").removesuffix("```").strip()
    return json.loads(candidate)


def _quality_report(report: Any) -> dict[str, Any]:
    return {
        "passed": report.passed,
        "stages": {
            name: {"status": stage.status, "issues": list(stage.issues)}
            for name, stage in report.stages.items()
        },
        "warnings": list(report.warnings),
        "risk_scores": dict(report.risk_scores),
    }


def _only_timing_density_blocking(stages: object) -> bool:
    """True only when TIMING_DENSITY is the sole BLOCKING validation stage.

    LF2-R4T-F13 real-production finding (Clip 10, live Luca episode): the
    split-fallback trigger this feeds used to require every individual
    BLOCKING issue *line* to contain the literal substring
    "DIALOGUE_DURATION_OVER_BUDGET" -- but TIMING_DENSITY emits several
    descriptive lines for one underlying problem (the budget/estimate line,
    a silent-tail note), so that check almost never passed even when
    TIMING_DENSITY was genuinely the only blocking stage. This permanently
    disqualified the dialogue-split fallback, forcing REPAIR_EXHAUSTED
    instead of a legitimate multi-Clip continuation for any over-length
    dialogue -- mirrors the same stage-name-based fix already applied to
    _is_dialogue_fit_only_critique below.
    """
    if not isinstance(stages, dict):
        return False
    blocking_stage_names = {
        name
        for name, stage in stages.items()
        if isinstance(stage, dict) and stage.get("status") == "BLOCKING"
    }
    return blocking_stage_names == {"TIMING_DENSITY"}


# LF2-R4T-F15-G section 8: stages a freshly-derived, segment-scoped ending
# would resolve on its own -- a stale full-proposal ending contradiction
# must not prevent legal segmentation of otherwise-valid long dialogue.
# Deliberately narrow: any OTHER co-occurring blocking stage (SILENT_AUDIO,
# SPEAKER_BINDING, INTRA_CLIP_TEMPORAL, ...) is a genuinely separate defect
# and must still block the split fallback, exactly like
# _only_timing_density_blocking already does.
_TOLERABLE_WITH_TIMING_SPLIT = frozenset({"TIMING_DENSITY", "ENDING_EVIDENCE", "ENDING_CONSISTENCY"})


def _timing_density_blocking_eligible_for_split(stages: object) -> bool:
    """True when TIMING_DENSITY is blocking and every other blocking stage
    (if any) is an ending-authority stage a fresh per-segment ending
    derivation would resolve. A strict superset of
    ``_only_timing_density_blocking`` -- every case that predicate accepts,
    this one also accepts."""
    if not isinstance(stages, dict):
        return False
    blocking_stage_names = {
        name
        for name, stage in stages.items()
        if isinstance(stage, dict) and stage.get("status") == "BLOCKING"
    }
    return (
        "TIMING_DENSITY" in blocking_stage_names
        and blocking_stage_names <= _TOLERABLE_WITH_TIMING_SPLIT
    )


def _is_dialogue_fit_only_critique(critique: dict[str, Any]) -> bool:
    """True only when every blocking issue is a dialogue-timing problem.

    LF2-R4T-F13 root cause (real Clip 6 truncation): the old check fired
    whenever "DIALOGUE_DURATION_OVER_BUDGET" appeared *anywhere* in the
    critique text, even when unrelated blocking issues (a temporal leak, a
    missing event realization) were simultaneously present. That produced a
    repair request that was both scope-restricted to "dialogue wording
    only" (see the DIALOGUE FIT REPAIR ONLY rules below) *and* implicitly
    still needed to fix the unrelated fields the restriction forbade
    touching -- an impossible task under the smaller 1024-token dialogue-fit
    budget, which is exactly what got truncated (finish_reason="length",
    completion_tokens=1024). Requiring TIMING_DENSITY to be the *only*
    blocking stage keeps the narrow, cheaper repair for genuine dialogue-fit
    cases and falls through to the full-budget general repair otherwise.
    """
    issues = critique.get("issues") or []
    if not issues:
        return False
    return all(str(item.get("stage", "")) == "TIMING_DENSITY" for item in issues)


def _build_clip_critique(report: Any) -> dict[str, Any]:
    issues: list[dict[str, str]] = []
    for stage_name, stage in report.stages.items():
        if stage.status == "BLOCKING":
            for issue in stage.issues:
                issues.append(
                    {
                        "severity": "CRITICAL",
                        "stage": stage_name,
                        "path": "ClipSpec",
                        "message": issue,
                    }
                )
    return {"passed": False, "issues": issues}


def _calculate_adaptive_repair_tokens(
    *,
    base_budget: int = 1536,
    original_completion_tokens: int | None = None,
    headroom: int = 512,
    safe_max: int = 3072,
) -> int:
    """Calculate an adaptive output token budget that fits full schema re-emission."""
    candidate = base_budget
    if original_completion_tokens and original_completion_tokens > 0:
        candidate = max(candidate, original_completion_tokens + headroom)
    return min(candidate, safe_max)


def _preserve_locked_repair_fields(
    repaired_spec: ClipSpec,
    original_spec: ClipSpec,
    *,
    presence_baseline: tuple[str, ...] | None = None,
    presence_repair_authorized: bool = False,
) -> tuple[ClipSpec, dict[str, Any]]:
    """Ensure immutable fields from original proposal are preserved across repair.

    B2-R1E (Section 9-12): ``present_subject_keys`` is REPAIR-SCOPE LOCKED by
    default. A repair round not explicitly authorized to touch presence
    (i.e. the critique that produced it carried no ``PRESENCE_CONSISTENCY``
    finding) must not silently drift the character-presence set -- any raw
    change is discarded and the previous, presence-authoritative value is
    restored. A round explicitly authorized by a presence-consistency
    finding (``presence_repair_authorized=True``) may change the set freely;
    its new value becomes the baseline for any FOLLOWING unrelated round.

    Returns ``(spec, diagnostics)`` -- diagnostics is always populated so the
    caller can attach it to that round's evidence regardless of whether a
    drift occurred (Section 18 observability requirement).
    """
    updates: dict[str, Any] = {}
    mode = getattr(original_spec, "_dialogue_mode", None)
    if mode is not None:
        object.__setattr__(repaired_spec, "_dialogue_mode", mode)
    source = getattr(original_spec, "_dialogue_mode_source", None)
    if source is not None:
        object.__setattr__(repaired_spec, "_dialogue_mode_source", source)
    if not repaired_spec.beat_event_ids and original_spec.beat_event_ids:
        updates["beat_event_ids"] = original_spec.beat_event_ids

    baseline = presence_baseline if presence_baseline is not None else original_spec.present_subject_keys
    raw_proposed = tuple(repaired_spec.present_subject_keys)
    drift_detected = raw_proposed != tuple(baseline)
    drift_restored = drift_detected and not presence_repair_authorized
    if drift_restored:
        updates["present_subject_keys"] = tuple(baseline)
    effective = tuple(baseline) if drift_restored else raw_proposed

    provenance_map = getattr(repaired_spec, "field_provenance", None)
    diagnostics = {
        "input_present_subject_keys": list(baseline),
        "raw_proposed_present_subject_keys": list(raw_proposed),
        "effective_present_subject_keys": list(effective),
        "presence_repair_authorized": presence_repair_authorized,
        "drift_detected": drift_detected,
        "drift_restored": drift_restored,
        "provenance": (
            provenance_map.get("present_subject_keys")
            if isinstance(provenance_map, dict)
            else None
        ),
    }

    if updates:
        repaired_spec = repaired_spec.model_copy(update=updates)
    return repaired_spec, diagnostics


def _deterministic_pre_validation_normalization(
    spec: ClipSpec, packet: StoryPacket
) -> ClipSpec:
    """Safe deterministic normalization before validation.

    Whitespace cleanup, dirty stage-direction/vocal/narrator routing, derived duration bounds.
    Never rewrites spoken dialogue wording or changes story intent.
    """
    from h3_studio.planning.dirty_script_sanitizer import (
        is_narrator_speaker,
        strip_and_route_dirty_turn,
    )

    label_by_key = {b.speaker_key: b.character_label for b in spec.bindings}
    cleaned_turns = []
    extra_vocals = list(spec.intentional_vocal_events)
    extra_actions: list[str] = []
    for turn in spec.dialogue_turns:
        if is_narrator_speaker(turn.speaker_key):
            continue
        raw_text = str(turn.text).strip() if turn.text else ""
        speaker_name = label_by_key.get(turn.speaker_key, turn.speaker_key)
        clean_text, vocals, perfs, visual_actions = strip_and_route_dirty_turn(
            raw_text, speaker_name=speaker_name
        )
        for ev in vocals:
            if ev not in extra_vocals:
                extra_vocals.append(ev)
        for act in visual_actions:
            if act not in extra_actions:
                extra_actions.append(act)
        if not clean_text:
            continue
        turn_updates: dict[str, Any] = {}
        if clean_text != turn.text:
            turn_updates["text"] = clean_text
        if perfs:
            joined = "; ".join(perfs)
            if not turn.performance_intent:
                turn_updates["performance_intent"] = joined
            elif joined not in turn.performance_intent:
                turn_updates["performance_intent"] = f"{turn.performance_intent}; {joined}"
        if turn_updates:
            turn = turn.model_copy(update=turn_updates)
        cleaned_turns.append(turn)

    if len(cleaned_turns) != len(spec.dialogue_turns):
        cleaned_turns = [
            t.model_copy(update={"order": idx}) for idx, t in enumerate(cleaned_turns, 1)
        ]

    updates: dict[str, Any] = {}
    if cleaned_turns != list(spec.dialogue_turns):
        updates["dialogue_turns"] = tuple(cleaned_turns)
    if tuple(extra_vocals) != spec.intentional_vocal_events:
        updates["intentional_vocal_events"] = tuple(extra_vocals)
    if extra_actions:
        merged_actions = " ".join([spec.actions.strip(), *extra_actions]).strip()
        if merged_actions != spec.actions:
            updates["actions"] = merged_actions
    head = max(0.0, min(5.0, float(getattr(spec, "silent_head_seconds", 0.0))))
    tail = max(0.0, min(5.0, float(getattr(spec, "silent_tail_seconds", 0.0))))
    if head != getattr(spec, "silent_head_seconds", 0.0):
        updates["silent_head_seconds"] = head
    if tail != getattr(spec, "silent_tail_seconds", 0.0):
        updates["silent_tail_seconds"] = tail
    if updates:
        spec = spec.model_copy(update=updates)
    return spec


def _repair_request_with_critique(
    *,
    original_spec: ClipSpec,
    critique: dict[str, Any],
    packet: StoryPacket,
    original_completion_tokens: int | None = None,
) -> LLMGenerationRequest:
    plan = packet.beat_execution_plan or packet.beat_progress
    dialogue_fit_only = _is_dialogue_fit_only_critique(critique)
    has_timing_over_budget = any(
        "DIALOGUE_DURATION_OVER_BUDGET" in str(issue) or "TIMING_DENSITY" in str(issue)
        for issue in critique.get("issues", [])
    )
    has_presence_conflict = any(
        str(issue.get("stage", "")) == "PRESENCE_CONSISTENCY"
        for issue in critique.get("issues", [])
    )
    speech_env = dict(packet.speech_production_envelope or {})
    avail_sec = speech_env.get("available_speech_sec", 3.6)
    max_words = speech_env.get("max_dialogue_words", 9)

    authority = {
        "act_id": (packet.current_act or {}).get("id"),
        "scene_id": (packet.current_scene or {}).get("id"),
        "beat_id": (packet.current_beat or {}).get("id"),
        "clip_index": packet.clip_index,
        "allowed_event_ids": list(plan.get("allowed_event_ids_this_clip") or []),
        "reserved_event_ids": list(plan.get("reserved_event_ids_for_future_clips") or []),
        "valid_speakers": list(packet.valid_speakers),
    }
    event_records = normalize_beat_events(
        (packet.current_beat or {}).get("required_event_records")
        or (packet.current_beat or {}).get("required_events", [])
    )
    allowed_ids = set(cast(list[Any], authority["allowed_event_ids"]))
    allowed_event_records = [
        item for item in event_records if str(item["event_id"]) in allowed_ids
    ]
    presence_context: dict[str, Any] | None = None
    if has_presence_conflict:
        # Section 11: minimum structured context for a presence-targeted
        # repair -- known roster, current declared presence, previous
        # approved actual-ending visible participants (where available), and
        # dialogue speaker obligations. Never the full planning history.
        history = packet.recent_accepted_clips or packet.canonical_history
        previous_ending_present = []
        if history:
            prev_ending = history[-1].get("actual_ending_state") or {}
            if isinstance(prev_ending, dict):
                previous_ending_present = list(
                    prev_ending.get("present_subject_keys")
                    or prev_ending.get("visible_participants")
                    or []
                )
        presence_context = {
            "known_character_roster": [
                {"speaker_key": binding.speaker_key, "character_label": binding.character_label}
                for binding in original_spec.bindings
            ],
            "current_present_subject_keys": list(original_spec.present_subject_keys),
            "previous_approved_ending_visible_participants": previous_ending_present,
            "dialogue_speaker_obligations": sorted(
                {turn.speaker_key for turn in original_spec.dialogue_turns}
            ),
        }
    content = stable_planner_json(
        {
            "invalid_clip_proposal": _creative_clip_payload(original_spec),
            "validator_errors": critique.get("issues", []),
            "blocking_issues": critique.get("issues", []),
            "current_authority": authority,
            "speech_production_envelope": speech_env,
            "allowed_event_records": allowed_event_records,
            **({"presence_consistency_context": presence_context} if presence_context else {}),
            "repair_rules": [
                "remove story identity labels",
                "preserve dramatic purpose",
                "preserve valid dialogue and continuity",
                "do not change speaker bindings",
                "do not change workflow, references or latent authority",
                "include the exact allowed event ID and title when the actions execute that event",
                "return a complete planned_ending_state with non-empty story_state, environment_state and speaker_boundary",
                "keep every bounded prose field within its schema limit; keep ShotIntent start_framing and end_framing concise (preferably under 300 and never over 500 characters) instead of copying long continuity text",
                "audio is ambience, foley, and non-verbal sound only; put every spoken word in dialogue_turns and remove dialogue labels or spoken-content summaries from audio",
                "when dialogue_mode is NO_DIALOGUE, keep dialogue_turns and intentional_vocal_events empty; do not add breathing, sighs, hums, groans, or other vocal events",
            ]
            + (
                [
                    "DIALOGUE FIT REPAIR ONLY: change only dialogue wording, turn segmentation or delivery timing",
                    "do not change actions, camera, purpose, story_intent, Beat, dramatic unit, bindings or event IDs",
                    f"spoken dialogue in dialogue_turns MUST fit within available_speech_sec ({avail_sec:.1f}s, maximum {max_words} words)",
                    "select or shorten only the opening phrase for this current clip; defer remaining Beat dialogue to subsequent clips",
                    "do not output multiple clips; return exactly one valid current ClipSpec matching the schema",
                ]
                if (dialogue_fit_only or has_timing_over_budget)
                else []
            )
            + (
                [
                    "PRESENCE_REFERENCE_CONFLICT: purpose/story_intent names a known character "
                    "who is excluded from present_subject_keys as though they physically appear "
                    "in this Clip. Resolve this by choosing exactly one: (A) if the character is "
                    "actually visible anywhere in this Clip, add their speaker_key to "
                    "present_subject_keys, or (B) if the character is genuinely absent/offscreen "
                    "for the entire Clip, keep them excluded from present_subject_keys AND remove "
                    "or rephrase the purpose/story_intent reference so it no longer implies they "
                    "appear -- never keep both an exclusion and a presence-implying reference.",
                    "do not simply add every known character to present_subject_keys by default -- "
                    "a character may be legitimately, entirely absent/offscreen for this Clip",
                    "present_subject_keys may only change to resolve this specific presence "
                    "contradiction; do not otherwise change speaker bindings, workflow, references "
                    "or latent authority",
                ]
                if has_presence_conflict
                else []
            ),
        },
    )
    repair_max_tokens = _calculate_adaptive_repair_tokens(
        base_budget=1536,
        original_completion_tokens=original_completion_tokens,
        headroom=512,
        safe_max=3072,
    )
    return LLMGenerationRequest(
        messages=(
            LLMMessage(role="system", content=REPAIR_SYSTEM_PROMPT),
            LLMMessage(role="user", content=content),
        ),
        json_schema=build_llm_clip_schema(
            tuple(str(item) for item in allowed_ids),
            tuple(packet.valid_speakers),
            fixed_dialogue_mode=getattr(original_spec, "_dialogue_mode", None),
            authored_line_ids=_authored_line_ids(packet),
        ),
        max_tokens=repair_max_tokens,
        temperature=0.1,
        top_p=0.9,
        use_request_generation_params=True,
        structured_output_mode="json_schema",
        cache_prompt=False,
    )


def _creative_clip_payload(spec: ClipSpec) -> dict[str, Any]:
    """Project compiled/backend fields out of a repair context."""
    return {
        key: value
        for key, value in spec.model_dump(mode="json").items()
        if key in LLMClipProposal.model_fields
    }


def _retry_request_after_invalid_response(
    request: LLMGenerationRequest,
    *,
    response_content: str,
    error: Exception,
) -> LLMGenerationRequest:
    """Retry an unparseable response without duplicating the planner packet."""
    diagnostic = stable_planner_json(
        {
            "previous_response_was_invalid": True,
            "message": "previous response was invalid",
            "validation_error": str(error)[:1000],
            "previous_response_tail": str(response_content or "")[-2000:],
            "instruction": "Return one valid JSON object matching the schema.",
        }
    )
    return request.model_copy(
        update={
            "messages": (*request.messages, LLMMessage(role="user", content=diagnostic)),
            "cache_prompt": False,
        }
    )


def _repair_request(
    request: LLMGenerationRequest,
    *,
    response_content: str,
) -> LLMGenerationRequest:
    """Compatibility repair for hierarchy/story-packet proposal APIs."""
    return _retry_request_after_invalid_response(
        request,
        response_content=response_content,
        error=ValueError("previous response was invalid"),
    )


def _request_metrics(request: LLMGenerationRequest) -> dict[str, Any]:
    serialized_messages = [message.model_dump(mode="json") for message in request.messages]
    encoded = json.dumps(serialized_messages, ensure_ascii=False, sort_keys=True).encode("utf-8")
    schema = (
        json.dumps(dict(request.json_schema), ensure_ascii=False, sort_keys=True).encode("utf-8")
        if request.json_schema is not None
        else b""
    )
    return {
        "request_message_bytes": len(encoded),
        "request_token_estimate": max(1, len(encoded) // 4),
        "request_max_tokens": request.max_tokens,
        "request_schema_hash": hashlib.sha256(schema).hexdigest() if schema else None,
        "response_format_mode": request.structured_output_mode,
    }


def _is_schema_unsupported(error: LLMProviderResponseError) -> bool:
    evidence = getattr(error, "evidence", {})
    body = str(evidence.get("response_body_tail") or "").casefold()
    return any(
        token in body
        for token in (
            "response_format",
            "json_schema",
            "grammar",
            "schema is not supported",
            "unknown field",
        )
    )
