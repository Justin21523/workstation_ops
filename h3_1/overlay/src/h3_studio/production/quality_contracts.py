"""Runtime quality contracts used by planning, rendering and review.

The objects in this module are deliberately independent from the provider and
from ComfyUI.  They make the limits and evidence carried across those
boundaries explicit and testable with ordinary Python fixtures.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import pairwise
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.production.speech_contract import (
    DEFAULT_HANDOFF_ALLOWANCE_SEC,
    DEFAULT_LISTENER_REACTION_ALLOWANCE_SEC,
    DEFAULT_NON_SPEECH_ACTION_ALLOWANCE_SEC,
    compute_available_speech_seconds,
)

QualityStatus = Literal["PASS", "WARNING", "BLOCKING", "NOT_EVALUATED"]
SpeechOperatingPointDecision = Literal[
    "QUALIFIED",
    "REPLAN_REQUIRED",
    "QUALIFICATION_ONLY",
    "NOT_APPLICABLE",
]

SpeechOccupancyPolicyClass = Literal[
    "SILENT_REACTION",
    "ACTION_HEAVY",
    "BALANCED",
    "DIALOGUE_HEAVY",
]


class SpeechOperatingPointEvaluation(BaseModel):
    """Backend decision for a proposed speech shape before Candidate freeze.

    This is deliberately separate from the timing budget.  The budget answers
    whether the authored words can fit; this evaluation answers whether the
    resulting speech shape is inside the empirically qualified production
    envelope.  It contains no character, Episode, or fixture-specific rules.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    policy_version: str = "t2-production-stability-envelope-v1"
    decision: SpeechOperatingPointDecision
    reason_code: str
    effective_target_sec: float = Field(ge=0)
    available_speech_sec: float = Field(ge=0)
    estimated_speech_sec: float = Field(ge=0)
    speech_occupancy_ratio: float = Field(ge=0)
    free_time_ratio: float = Field(ge=0, le=1)
    word_count: int = Field(ge=0)
    turn_count: int = Field(ge=0)
    handoff_count: int = Field(ge=0)
    delivery_intents: tuple[str, ...] = ()
    delivery_rates_wps: tuple[float, ...] = ()
    split_required: bool = False
    evidence_basis: tuple[str, ...] = ()
    occupancy_policy_class: SpeechOccupancyPolicyClass = "BALANCED"
    occupancy_soft_target: float = Field(default=0.0, ge=0)
    occupancy_below_soft_target: bool = False


# T2-A evidence basis: SLOW/NATURAL have clean bounded-reroll samples, while
# the aggressive typed rate has nine rejected real candidates and no clean
# sample.
#
# IMPORTANT (Batch K): low speech *occupancy* alone is never a blocking
# condition, for any clip-purpose class -- including DIALOGUE_HEAVY.  A short,
# story-correct line that leaves time for action, reaction, camera movement,
# expression, silence, environmental storytelling, or speaker handoff is a
# perfectly valid Clip.  ``LOW_OCCUPANCY_SOFT_TARGETS`` below are advisory
# pacing targets only -- they inform telemetry/warnings and temporal-packing
# preference (how much of a proposed dialogue sequence to pack into the
# current Clip), never pass/fail.  The only path by which an otherwise-valid
# ClipSpec may become REPLAN_REQUIRED is a genuine, concrete story-contract
# failure (see ``evaluate_story_requirement_completeness``): a required Beat
# event not advanced, a required dialogue semantic obligation missing, an
# explicit Clip objective not advanced, or an exit/precondition violation.
SPEECH_OPERATING_ENVELOPE_POLICY_VERSION = "t2-production-stability-envelope-v1"
LOW_OCCUPANCY_REPLAN_BOUNDARY = 0.55
UNQUALIFIED_DELIVERY_INTENTS = frozenset({"FAST_URGENT"})

# Advisory soft occupancy targets per clip-purpose class.  These are never
# used as pass/fail gates (see module docstring above) -- only as telemetry
# and as a preference signal for the temporal packer.
LOW_OCCUPANCY_SOFT_TARGETS: dict[SpeechOccupancyPolicyClass, float] = {
    "SILENT_REACTION": 0.0,
    "ACTION_HEAVY": 0.15,
    "BALANCED": 0.35,
    "DIALOGUE_HEAVY": 0.55,
}

# Dramatic roles (from story/pacing_authority.py scheduled units) mapped onto
# an advisory occupancy policy class.  Unknown/missing roles fall back to
# BALANCED.  Never wired into a hard gate -- see module docstring.
_DRAMATIC_ROLE_OCCUPANCY_POLICY: dict[str, SpeechOccupancyPolicyClass] = {
    "ESTABLISH": "BALANCED",
    "DEVELOP": "BALANCED",
    "ESCALATE": "DIALOGUE_HEAVY",
    "TURN": "DIALOGUE_HEAVY",
    "PAYOFF": "DIALOGUE_HEAVY",
    "EXIT": "ACTION_HEAVY",
    "BRIDGE": "BALANCED",
    "REACTION": "SILENT_REACTION",
    "ACTION": "ACTION_HEAVY",
}


def classify_speech_occupancy_policy(
    dramatic_role_or_purpose: str | None,
) -> SpeechOccupancyPolicyClass:
    """Classify a Clip's advisory speech-occupancy policy from its dramatic role.

    This is a soft, telemetry/packing-preference signal only.  It must never
    be used to invalidate an otherwise-valid ClipSpec -- see
    ``LOW_OCCUPANCY_SOFT_TARGETS`` and the module docstring above.
    """

    if not dramatic_role_or_purpose:
        return "BALANCED"
    return _DRAMATIC_ROLE_OCCUPANCY_POLICY.get(
        str(dramatic_role_or_purpose).strip().upper(), "BALANCED"
    )


class SpeechProductionEnvelope(BaseModel):
    """The speech capacity shown to the creative planner before generation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    operating_envelope_policy_version: str = SPEECH_OPERATING_ENVELOPE_POLICY_VERSION
    effective_new_footage_sec: float = Field(ge=0)
    available_speech_sec: float = Field(ge=0)
    silent_head_sec: float = Field(ge=0)
    silent_tail_sec: float = Field(ge=0)
    expected_speaker_count: int = Field(ge=0)
    speaker_handoff_count: int = Field(ge=0)
    handoff_allowance_sec: float = Field(ge=0)
    non_speech_action_allowance_sec: float = Field(ge=0)
    recommended_total_words: int = Field(ge=0)
    hard_max_estimated_speech_sec: float = Field(ge=0)
    language: str = Field(min_length=1)
    current_dramatic_unit: str = ""
    profile: dict[str, Any] = Field(default_factory=dict)
    clip_runtime_seconds: float = Field(default=0.0, ge=0)
    reserved_silent_head_seconds: float = Field(default=0.0, ge=0)
    reserved_silent_tail_seconds: float = Field(default=0.0, ge=0)
    single_speaker_available_sec: float = Field(default=0.0, ge=0)
    multi_speaker_available_sec: float = Field(default=0.0, ge=0)
    single_speaker_word_budget: int = Field(default=0, ge=0)
    multi_speaker_word_budget: int = Field(default=0, ge=0)
    max_dialogue_words: int = Field(default=0, ge=0)
    normal_wps: float = Field(default=2.65, gt=0)


class ActiveSpeechBinding(BaseModel):
    """One turn's resolved speaking authority, never inferred from position."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_index: int = Field(ge=1)
    speaker_key: str = Field(min_length=1)
    subject_id: str = Field(min_length=1)
    entity_id: str = Field(min_length=1)
    reference_version_id: str = Field(min_length=1)
    reference_checksum: str = Field(min_length=64, max_length=128)
    voice_authority_slot: int = Field(ge=1)
    active_speech_audio_slot: int = Field(ge=1)
    staged_path: str = Field(min_length=1)
    staged_checksum: str = Field(min_length=64, max_length=128)
    api_path: str = Field(min_length=1)


class DialogueContinuationSegment(BaseModel):
    """An exact, ordered production segment of one requested dialogue chain."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    continuation_id: str = Field(min_length=1)
    plan_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    episode_id: str = Field(min_length=1)
    beat_id: str = Field(min_length=1)
    dramatic_unit_id: str = Field(min_length=1)
    source_dialogue_sha256: str = Field(min_length=64, max_length=64)
    segment_index: int = Field(ge=1)
    segment_count: int = Field(ge=1)
    speaker_sequence: tuple[str, ...] = ()
    dialogue: str = Field(min_length=1)
    dialogue_sha256: str = Field(min_length=64, max_length=64)
    planned_silent_head_sec: float = Field(ge=0)
    planned_silent_tail_sec: float = Field(ge=0)
    status: str = "PLANNED"


class DialogueContinuationPlan(BaseModel):
    """Persistent plan metadata; segments are materialized one at a time."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    continuation_id: str = Field(min_length=1)
    plan_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    episode_id: str = Field(min_length=1)
    beat_id: str = Field(min_length=1)
    dramatic_unit_id: str = Field(min_length=1)
    source_dialogue_sha256: str = Field(min_length=64, max_length=64)
    segment_count: int = Field(ge=2)
    current_segment_index: int = Field(ge=1)
    status: str = "ACTIVE"
    segments: tuple[DialogueContinuationSegment, ...] = Field(min_length=2)


class CandidateQualityReport(BaseModel):
    """Aggregated pre/post-render evidence; unevaluated is not a pass."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: str = Field(min_length=1)
    quality_version: str = "f11-quality-report-v1"
    overall_status: QualityStatus
    components: dict[str, dict[str, Any]] = Field(default_factory=dict)
    evidence_complete: bool = False
    automatic_decision_eligibility: str = "HOLD_FOR_HUMAN"
    policy_profile: str | None = None
    policy_version: str | None = None
    expected_dialogue_sha256: str | None = None
    observed_transcript: str | None = None
    generated_at: str | None = None


def _word_tokens(text: str) -> list[str]:
    return re.findall(r"[\w]+(?:['\u2019][\w]+)?", text.casefold())


def dialogue_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_speech_production_envelope(
    *,
    effective_new_footage_sec: float,
    silent_head_sec: float,
    silent_tail_sec: float,
    speaker_keys: Sequence[str],
    speaker_sequence: Sequence[str] | None = None,
    handoff_allowance_sec: float = DEFAULT_HANDOFF_ALLOWANCE_SEC,
    non_speech_action_allowance_sec: float = DEFAULT_NON_SPEECH_ACTION_ALLOWANCE_SEC,
    listener_reaction_allowance_sec: float = DEFAULT_LISTENER_REACTION_ALLOWANCE_SEC,
    language: str = "English",
    profile: dict[str, float] | None = None,
    current_dramatic_unit: str = "",
) -> SpeechProductionEnvelope:
    """Calculate conservative speech capacity without character hardcoding."""

    rates = dict(profile or {"normal_wps": 2.65, "fast_wps": 3.05, "slow_wps": 2.15})
    unique_speakers = tuple(dict.fromkeys(str(key) for key in speaker_keys if str(key)))
    normal_wps = max(float(rates.get("normal_wps", 2.65)), 0.1)

    single_available = compute_available_speech_seconds(
        effective_new_footage_sec=float(effective_new_footage_sec),
        silent_head_sec=float(silent_head_sec),
        silent_tail_sec=float(silent_tail_sec),
        handoff_count=0,
        has_turns=True,
        has_camera_movement=False,
        handoff_allowance_sec=handoff_allowance_sec,
        listener_reaction_allowance_sec=listener_reaction_allowance_sec,
        non_speech_action_allowance_sec=non_speech_action_allowance_sec,
    )
    multi_available = compute_available_speech_seconds(
        effective_new_footage_sec=float(effective_new_footage_sec),
        silent_head_sec=float(silent_head_sec),
        silent_tail_sec=float(silent_tail_sec),
        handoff_count=1,
        has_turns=True,
        has_camera_movement=False,
        handoff_allowance_sec=handoff_allowance_sec,
        listener_reaction_allowance_sec=listener_reaction_allowance_sec,
        non_speech_action_allowance_sec=non_speech_action_allowance_sec,
    )

    if speaker_sequence is not None and len(speaker_sequence) > 0:
        handoffs = sum(
            1 for left, right in pairwise(speaker_sequence) if str(left) != str(right)
        )
        # For legacy compatibility with test fixtures that explicitly specify handoff sequences
        # but expect reaction_allowance not to be deducted from available_speech_sec if listeners
        # are not modelled, we use exact formula matching build_dialogue_timing_budget when turns exist.
        available = max(
            0.0,
            float(effective_new_footage_sec)
            - float(silent_head_sec)
            - float(silent_tail_sec)
            - handoffs * float(handoff_allowance_sec)
            - float(non_speech_action_allowance_sec),
        )
    else:
        handoffs = 0
        available = single_available

    single_word_budget = max(0, int(single_available * normal_wps))
    multi_word_budget = max(0, int(multi_available * normal_wps))
    max_words = max(0, int(available * normal_wps))
    recommended_words = max(0, int(available * normal_wps * 0.85))

    return SpeechProductionEnvelope(
        operating_envelope_policy_version=SPEECH_OPERATING_ENVELOPE_POLICY_VERSION,
        effective_new_footage_sec=float(effective_new_footage_sec),
        available_speech_sec=round(available, 6),
        silent_head_sec=float(silent_head_sec),
        silent_tail_sec=float(silent_tail_sec),
        expected_speaker_count=len(unique_speakers),
        speaker_handoff_count=handoffs,
        handoff_allowance_sec=float(handoff_allowance_sec),
        non_speech_action_allowance_sec=float(non_speech_action_allowance_sec),
        recommended_total_words=recommended_words,
        hard_max_estimated_speech_sec=round(available, 6),
        language=language,
        current_dramatic_unit=current_dramatic_unit,
        profile=rates,
        clip_runtime_seconds=float(effective_new_footage_sec),
        reserved_silent_head_seconds=float(silent_head_sec),
        reserved_silent_tail_seconds=float(silent_tail_sec),
        single_speaker_available_sec=round(single_available, 6),
        multi_speaker_available_sec=round(multi_available, 6),
        single_speaker_word_budget=single_word_budget,
        multi_speaker_word_budget=multi_word_budget,
        max_dialogue_words=max_words,
        normal_wps=normal_wps,
    )


def evaluate_speech_operating_point(
    spec: Any,
    *,
    timing_budget: Any,
    policy_version: str = SPEECH_OPERATING_ENVELOPE_POLICY_VERSION,
    low_occupancy_boundary: float = LOW_OCCUPANCY_REPLAN_BOUNDARY,
    occupancy_policy_class: SpeechOccupancyPolicyClass = "BALANCED",
) -> SpeechOperatingPointEvaluation:
    """Classify one proposed speech shape against the production envelope.

    The classification is intentionally conservative and backend-owned:

    * silent Clips do not have a speech operating point;
    * hard segmentation is required when the conservative (safe) speech
      duration does not fit the available window -- this is the only
      *feasibility* failure this function can report;
    * low speech *occupancy* is never a blocking condition by itself, for
      any clip-purpose class -- it is reported as an advisory
      ``occupancy_below_soft_target`` flag only (see module docstring and
      ``LOW_OCCUPANCY_SOFT_TARGETS``);
    * the currently unqualified aggressive rate is never silently submitted.

    ``timing_budget`` is the already-derived authority from
    ``build_dialogue_timing_budget``.  No raw LLM prose is inspected here.
    """

    soft_target = LOW_OCCUPANCY_SOFT_TARGETS.get(occupancy_policy_class, low_occupancy_boundary)
    turns = tuple(sorted(getattr(spec, "dialogue_turns", ()), key=lambda item: item.order))
    if not turns:
        return SpeechOperatingPointEvaluation(
            policy_version=policy_version,
            decision="NOT_APPLICABLE",
            reason_code="NO_AUTHORIZED_SPEECH",
            effective_target_sec=float(timing_budget.effective_new_footage_sec),
            available_speech_sec=float(timing_budget.available_speech_sec),
            estimated_speech_sec=float(timing_budget.estimated_speech_sec),
            speech_occupancy_ratio=0.0,
            free_time_ratio=1.0,
            word_count=0,
            turn_count=0,
            handoff_count=int(timing_budget.speaker_handoff_count),
            split_required=bool(timing_budget.split_required),
            occupancy_policy_class=occupancy_policy_class,
            occupancy_soft_target=soft_target,
            occupancy_below_soft_target=False,
        )

    intent_values = {
        str(intent.value)
        for turn in turns
        for intent in (getattr(turn, "speech_rate", None), getattr(turn, "delivery_intent", None))
        if intent is not None
    }
    intents = tuple(sorted(intent_values))
    rates = tuple(
        float(item.get("speech_rate_wps", 0.0))
        for item in timing_budget.per_turn_estimates
        if isinstance(item, dict)
    )
    occupancy = (
        float(timing_budget.estimated_speech_sec)
        / float(timing_budget.available_speech_sec)
        if float(timing_budget.available_speech_sec) > 0
        else 1.0
    )
    bounded_occupancy = max(0.0, occupancy)
    free_time_ratio = max(0.0, min(1.0, 1.0 - (bounded_occupancy if bounded_occupancy <= 1.0 else 1.0)))
    below_soft_target = bounded_occupancy < soft_target
    common = {
        "policy_version": policy_version,
        "effective_target_sec": float(timing_budget.effective_new_footage_sec),
        "available_speech_sec": float(timing_budget.available_speech_sec),
        "estimated_speech_sec": float(timing_budget.estimated_speech_sec),
        "speech_occupancy_ratio": round(bounded_occupancy, 6),
        "free_time_ratio": round(free_time_ratio, 6),
        "word_count": sum(len(str(turn.text).split()) for turn in turns),
        "turn_count": len(turns),
        "handoff_count": int(timing_budget.speaker_handoff_count),
        "delivery_intents": intents,
        "delivery_rates_wps": rates,
        "split_required": bool(timing_budget.split_required),
        "evidence_basis": (
            "T2-A SLOW/NATURAL clean real samples after bounded reroll",
            "T2-A aggressive typed-rate diagnostics: 9 rejected real candidates",
        ),
        "occupancy_policy_class": occupancy_policy_class,
        "occupancy_soft_target": soft_target,
        "occupancy_below_soft_target": below_soft_target,
    }
    if timing_budget.status == "BLOCK":
        return SpeechOperatingPointEvaluation(
            **common,
            decision="REPLAN_REQUIRED",
            reason_code="DIALOGUE_SEGMENTATION_REQUIRED",
        )
    # Batch K: low occupancy is advisory-only, for every occupancy policy
    # class including DIALOGUE_HEAVY.  It never returns REPLAN_REQUIRED by
    # itself -- only ``evaluate_story_requirement_completeness`` (a separate,
    # concrete story-contract check) may do that.  The below-target flag is
    # still reported for telemetry, pacing warnings, and temporal-packing
    # preference.
    if any(intent in UNQUALIFIED_DELIVERY_INTENTS for intent in intents):
        return SpeechOperatingPointEvaluation(
            **common,
            decision="QUALIFICATION_ONLY",
            reason_code="DELIVERY_RATE_NOT_EMPIRICALLY_QUALIFIED",
        )
    return SpeechOperatingPointEvaluation(
        **common,
        decision="QUALIFIED",
        reason_code=(
            "LOW_OCCUPANCY_ADVISORY" if below_soft_target else "INSIDE_CURRENT_PRODUCTION_ENVELOPE"
        ),
    )


class StoryRequirementCompletenessEvaluation(BaseModel):
    """The only legitimate path by which a technically-valid ClipSpec (correct
    schema, correct timing) may still be blocked before freeze.

    Speech occupancy percentage is never inspected here -- only whether a
    concrete story contract is unmet: a required Beat event missing at the
    Beat's own designated exit point, with no future scheduled unit left to
    carry it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: Literal["SATISFIED", "REPLAN_REQUIRED"] = "SATISFIED"
    reason_code: str = "NO_BEAT_EXECUTION_PLAN"
    missing_required_event_ids: tuple[str, ...] = ()


def evaluate_story_requirement_completeness(
    spec: Any,
    *,
    beat_execution_plan: dict[str, Any] | None,
) -> StoryRequirementCompletenessEvaluation:
    """Check the Clip against its Beat's required-event contract.

    A Clip that is *not* the Beat's currently-designated exit-eligible unit
    is always SATISFIED here -- required events may legitimately continue
    into later Clips (that is the whole point of multi-Clip temporal
    planning).  Only when this Clip is the exit-eligible unit *and* required
    events remain unaddressed does this return REPLAN_REQUIRED.
    """

    if not beat_execution_plan:
        return StoryRequirementCompletenessEvaluation()

    current_unit = beat_execution_plan.get("current_scheduled_unit") or {}
    if not bool(current_unit.get("exit_allowed", False)):
        return StoryRequirementCompletenessEvaluation()

    remaining_ids = tuple(
        str(item) for item in (beat_execution_plan.get("required_event_ids_remaining") or ())
    )
    if not remaining_ids:
        return StoryRequirementCompletenessEvaluation()

    # Build a permissive identity set from whatever the compiled ClipSpec
    # actually exposes: explicit event ids if present, otherwise titles
    # (matched case-insensitively against the Beat's required_event_records).
    proposed_ids = {
        str(item)
        for item in (getattr(spec, "beat_event_ids_proposed", None) or ())
    }
    proposed_titles = {
        str(item).strip().casefold()
        for item in (getattr(spec, "beat_events_proposed", None) or ())
    }
    title_by_id = {
        str(record.get("event_id")): str(record.get("title", "")).strip().casefold()
        for record in (beat_execution_plan.get("required_event_records") or ())
        if isinstance(record, dict) and record.get("event_id")
    }

    def _is_addressed(event_id: str) -> bool:
        if event_id in proposed_ids:
            return True
        title = title_by_id.get(event_id)
        return bool(title) and title in proposed_titles

    still_missing = tuple(event_id for event_id in remaining_ids if not _is_addressed(event_id))
    if not still_missing:
        return StoryRequirementCompletenessEvaluation()

    return StoryRequirementCompletenessEvaluation(
        decision="REPLAN_REQUIRED",
        reason_code="REQUIRED_BEAT_EVENT_MISSING_AT_EXIT",
        missing_required_event_ids=still_missing,
    )


def compare_transcript(expected: str, observed: str) -> dict[str, Any]:
    """Compare word order without requiring punctuation or literal casing."""

    expected_tokens = _word_tokens(expected)
    observed_tokens = _word_tokens(observed)
    if not expected_tokens:
        return {
            "expected_word_count": 0,
            "observed_word_count": len(observed_tokens),
            "coverage_ratio": 1.0 if not observed_tokens else 0.0,
            "missing_words": [],
            "unexpected_words": observed_tokens,
            "trailing_words": observed_tokens,
            "trailing_speech_detected": bool(observed_tokens),
        }
    matched = 0
    cursor = 0
    missing: list[str] = []
    matched_positions: list[int] = []
    for token in expected_tokens:
        try:
            index = observed_tokens.index(token, cursor)
        except ValueError:
            missing.append(token)
            continue
        matched += 1
        matched_positions.append(index)
        cursor = index + 1
    expected_counts = Counter(expected_tokens)
    observed_counts = Counter(observed_tokens)
    unexpected: list[str] = []
    for token, count in observed_counts.items():
        unexpected.extend([token] * max(0, count - expected_counts.get(token, 0)))
    order_valid = matched_positions == sorted(matched_positions)
    coverage = matched / len(expected_tokens)
    trailing_words: list[str] = []
    if matched_positions:
        last_pos = matched_positions[-1]
        trailing_words = observed_tokens[last_pos + 1 :]
    trailing_speech_detected = len(trailing_words) > 0
    return {
        "expected_word_count": len(expected_tokens),
        "observed_word_count": len(observed_tokens),
        "matched_word_count": matched,
        "coverage_ratio": round(coverage, 6),
        "missing_words": missing,
        "unexpected_words": unexpected,
        "trailing_words": trailing_words,
        "trailing_speech_detected": trailing_speech_detected,
        "recognized_expected_words": [expected_tokens[index] for index in range(len(expected_tokens)) if expected_tokens[index] not in missing],
        "sequence_order_valid": order_valid,
    }


def speech_adherence_result(
    *, expected: str, observed: str, expected_sha256: str | None = None
) -> dict[str, Any]:
    comparison = compare_transcript(expected, observed)
    expected_words = int(comparison["expected_word_count"])
    unexpected_ratio = (
        len(comparison["unexpected_words"]) / max(int(comparison["observed_word_count"]), 1)
    )
    coverage = float(comparison["coverage_ratio"])
    trailing_detected = bool(comparison.get("trailing_speech_detected", False))

    if trailing_detected:
        status: QualityStatus = "BLOCKING"
        failure_class = "DIALOGUE_EXTRA"
    elif coverage >= 0.85 and unexpected_ratio <= 0.15:
        status = "PASS"
        failure_class = "DIALOGUE_MATCH"
    elif coverage >= 0.65 and unexpected_ratio <= 0.25:
        status = "WARNING"
        failure_class = "DIALOGUE_EXTRA" if comparison["unexpected_words"] else "DIALOGUE_MATCH"
    else:
        status = "BLOCKING"
        if not comparison["matched_word_count"] and comparison["observed_word_count"]:
            failure_class = "GIBBERISH_OR_UNRELATED_SPEECH"
        elif comparison["missing_words"] and not comparison["unexpected_words"]:
            failure_class = "DIALOGUE_TRUNCATED" if comparison["observed_word_count"] < expected_words else "DIALOGUE_MISSING"
        elif comparison["unexpected_words"]:
            failure_class = "DIALOGUE_EXTRA"
        else:
            failure_class = "DIALOGUE_MISSING"
    return {
        "status": status,
        "expected_text": expected,
        "expected_sha256": expected_sha256 or dialogue_sha256(expected),
        "observed_transcript": observed,
        "expected_word_count": expected_words,
        **comparison,
        "unexpected_ratio": round(unexpected_ratio, 6),
        "failure_class": failure_class,
        "code": "SPEECH_ADHERENCE_FAILED" if status == "BLOCKING" else None,
    }


def silent_speech_result(observed: str) -> dict[str, Any]:
    tokens = _word_tokens(observed)
    status: QualityStatus = "BLOCKING" if len(tokens) >= 2 else "PASS"
    return {
        "status": status,
        "observed_transcript": observed,
        "recognized_word_count": len(tokens),
        "code": "UNEXPECTED_SPEECH_DETECTED" if status == "BLOCKING" else None,
    }


def aggregate_quality_status(components: Iterable[dict[str, Any]]) -> QualityStatus:
    statuses = [str(item.get("status", "NOT_EVALUATED")) for item in components]
    if "BLOCKING" in statuses:
        return "BLOCKING"
    if "WARNING" in statuses:
        return "WARNING"
    if statuses and all(value == "PASS" for value in statuses):
        return "PASS"
    return "NOT_EVALUATED"
