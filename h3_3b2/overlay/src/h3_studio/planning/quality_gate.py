from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from h3_studio.planning.dialogue_leak import find_dialogue_leaks
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.director import assess_shot_continuity, assess_spatial_continuity
from h3_studio.production.ending_consistency import validate_ending_state_consistency
from h3_studio.production.ending_state import validate_planned_ending_state
from h3_studio.planning.h3_prompt_v3.budget import COMPILER_OWNS_TIMING
from h3_studio.production.speech_contract import (
    build_dialogue_timing_budget,
    validate_silent_text_audio,
)
from h3_studio.story.structured_events import normalize_beat_events
from h3_studio.story.temporal import EnvironmentContinuityState, validate_same_scene_continuity


def detect_micro_action_repetition(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Reject an unadvanced repeat of the most recent approved Clip."""
    if packet is None or packet.beat_progress.get("accepted_clip_count", 0) <= 0:
        return []
    history = packet.recent_accepted_clips
    if not history:
        return []
    previous = history[-1]
    previous_purpose = str(previous.get("purpose") or "")
    previous_actions = str(previous.get("actions") or previous.get("actual_ending_state") or "")
    current_purpose = " ".join(spec.purpose.casefold().split())
    current_actions = " ".join(spec.actions.casefold().split())
    old_purpose = " ".join(previous_purpose.casefold().split())
    old_actions = " ".join(previous_actions.casefold().split())
    is_same_purpose = bool(
        current_purpose
        and (
            current_purpose == old_purpose
            or current_purpose in old_purpose
            or old_purpose in current_purpose
        )
    )
    is_same_actions = bool(
        current_actions
        and (
            current_actions == old_actions
            or current_actions[:80] == old_actions[:80]
        )
    )
    if is_same_purpose and is_same_actions and spec.clip_mode not in {"BRIDGE", "HOLD", "TRANSITION"}:
        remaining = packet.beat_progress.get("required_events_remaining", [])
        if remaining and not set(spec.beat_events_advanced).intersection(map(str, remaining)):
            return [
                "MICRO_ACTION_REPETITION: Clip repeats previous actions without advancing remaining beat events"
            ]
    return []


def detect_scheduled_unit_repetition(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Block a proposal that reuses an already completed scheduled unit.

    The unit ID is backend schedule evidence, never a free-text identity
    inferred from the proposal.  Historical packets may not contain this
    metadata, so the legacy micro-action check remains the compatibility
    fallback for those packets.
    """

    if packet is None:
        return []
    plan = packet.beat_execution_plan or packet.beat_progress
    current = plan.get("current_scheduled_unit") or {}
    current_id = str(current.get("unit_id") or "") if isinstance(current, dict) else ""
    completed_ids = {
        str(item)
        for item in (plan.get("do_not_repeat_unit_ids") or plan.get("recently_completed_unit_ids") or ())
    }
    if not current_id or current_id not in completed_ids:
        return []
    if spec.beat_event_ids or spec.beat_events_advanced:
        return []
    return [
        "REPEATED_COMPLETED_DRAMATIC_UNIT: proposal targets an already completed scheduled unit"
    ]


def detect_recent_dialogue_repetition(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Reject an un-authorized exact dialogue repeat from approved canon."""

    if packet is None or not spec.dialogue_turns:
        return []
    proposed = {
        " ".join(turn.text.casefold().split())
        for turn in spec.dialogue_turns
        if turn.text.strip()
    }
    if not proposed:
        return []
    for previous in packet.recent_accepted_clips:
        previous_spec = previous.get("clip_spec") or {}
        previous_turns = previous_spec.get("dialogue_turns") or []
        previous_text = {
            " ".join(str(turn.get("text") or "").casefold().split())
            for turn in previous_turns
            if isinstance(turn, dict) and str(turn.get("text") or "").strip()
        }
        if proposed.intersection(previous_text) and not packet.clip_planning_envelope.get(
            "authored_callback_allowed", False
        ):
            return [
                "REPEATED_DIALOGUE: proposed dialogue repeats an approved line without authored callback authority"
            ]
    return []


# PR-4: advisory-only thresholds, PROPOSED (not derived from an existing
# standard), centrally defined here rather than scattered.
_STORY_STALL_WINDOW = 3
_EMOTION_REPEAT_WINDOW = 3
_NEAR_DUPLICATE_DIALOGUE_THRESHOLD = 0.85
_NEAR_DUPLICATE_MIN_LENGTH = 8


def detect_story_progress_stall(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Advisory: N consecutive ACTION-mode accepted Clips in the CURRENT
    Beat, with a real remaining required event and zero structural evidence
    of change (no beat event advanced, no emotional/relationship/subtext
    declared).

    Deliberately conservative to avoid flagging legitimate slow pacing:
    - Scoped to the current Beat only (via the Clip's own beat_id) -- a
      Clip from an earlier, already-exited Beat never counts.
    - Requires beat_execution_plan.required_events_remaining to be
      genuinely non-empty right now -- a Beat with nothing left to advance
      is not "stalled."
    - Any BRIDGE/HOLD/TRANSITION Clip in the window breaks the streak --
      those modes are validated by their own justification rule
      (validate_story_alignment) and are not re-penalized here.
    - Uses only structural fields already required for genuine Beat
      progress (beat_events_advanced, emotional_goal, relationship_change,
      subtext) -- never prose similarity.
    """
    if packet is None or not packet.current_beat:
        return []
    beat_id = packet.current_beat.get("id")
    if not beat_id:
        return []
    plan = packet.beat_execution_plan or packet.beat_progress
    if not plan.get("required_events_remaining"):
        return []
    same_beat = [
        item
        for item in packet.recent_accepted_clips
        if isinstance(item, dict) and item.get("beat_id") == beat_id
    ]
    if len(same_beat) < _STORY_STALL_WINDOW:
        return []
    window = same_beat[-_STORY_STALL_WINDOW:]

    def _has_progress_evidence(clip_spec: dict[str, object]) -> bool:
        if clip_spec.get("beat_events_advanced"):
            return True
        return any(
            bool(clip_spec.get(field))
            for field in ("emotional_goal", "relationship_change", "subtext")
        )

    def _is_plain_action(clip_spec: dict[str, object]) -> bool:
        return bool(clip_spec.get("clip_mode", "ACTION") == "ACTION")

    stalled = all(
        _is_plain_action(item.get("clip_spec") or {})
        and not _has_progress_evidence(item.get("clip_spec") or {})
        for item in window
    )
    if stalled:
        return [
            f"CREATIVE_STORY_PROGRESS_STALL_REVIEW: the last {_STORY_STALL_WINDOW} "
            "accepted Clips in this Beat advanced no scheduled event and declared "
            "no emotional/relationship/informational change"
        ]
    return []


def detect_repeated_emotional_goal(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Advisory: the same emotional_goal text held identically across N
    consecutive accepted Clips plus the current proposal.

    A sustained emotional state can be entirely correct -- this is
    deliberately WARNING-tier evidence for a human to judge, not a rule
    that forces emotional change every Clip.
    """
    if packet is None or not spec.emotional_goal:
        return []
    current = " ".join(spec.emotional_goal.casefold().split())
    if not current:
        return []
    history = packet.recent_accepted_clips[-(_EMOTION_REPEAT_WINDOW - 1):]
    if len(history) < _EMOTION_REPEAT_WINDOW - 1:
        return []
    all_match = all(
        " ".join(
            str((item.get("clip_spec") or {}).get("emotional_goal") or "").casefold().split()
        )
        == current
        for item in history
    )
    if all_match:
        return [
            f"CREATIVE_SUSTAINED_EMOTIONAL_GOAL_REVIEW: emotional_goal has been "
            f"identical across the last {_EMOTION_REPEAT_WINDOW} accepted Clips"
        ]
    return []


def detect_near_duplicate_dialogue(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Advisory: a proposed line is a deterministic near-duplicate (not
    exact -- that is detect_recent_dialogue_repetition's job) of an
    approved line, e.g. "We need to leave now." vs "We have to leave now."

    Uses only stdlib difflib.SequenceMatcher -- no embeddings, no semantic
    model, no LLM judging. Short lines are excluded (a coincidental ratio
    on a short string is not meaningful evidence).
    """
    if packet is None or not spec.dialogue_turns:
        return []
    if packet.clip_planning_envelope.get("authored_callback_allowed", False):
        return []
    proposed_lines = [
        " ".join(turn.text.casefold().split())
        for turn in spec.dialogue_turns
        if turn.text.strip()
    ]
    for previous in packet.recent_accepted_clips:
        previous_spec = previous.get("clip_spec") if isinstance(previous, dict) else None
        previous_turns = (previous_spec or {}).get("dialogue_turns") or []
        previous_lines = [
            " ".join(str(turn.get("text") or "").casefold().split())
            for turn in previous_turns
            if isinstance(turn, dict) and str(turn.get("text") or "").strip()
        ]
        for current_line in proposed_lines:
            if len(current_line) < _NEAR_DUPLICATE_MIN_LENGTH:
                continue
            for old_line in previous_lines:
                if current_line == old_line or len(old_line) < _NEAR_DUPLICATE_MIN_LENGTH:
                    continue
                ratio = difflib.SequenceMatcher(None, current_line, old_line).ratio()
                if ratio >= _NEAR_DUPLICATE_DIALOGUE_THRESHOLD:
                    return [
                        "CREATIVE_NEAR_DUPLICATE_DIALOGUE_REVIEW: proposed line closely "
                        "resembles an approved line without authored callback authority"
                    ]
    return []


def detect_repeated_performance_combination(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Advisory: the SAME Subject repeats an identical
    (motion_action, posture, gaze_target, interaction_target) combination
    from the immediately previous accepted Clip.

    Deliberately narrow: persistent physical STATE (e.g. remaining seated)
    is not itself suspicious and must not be flagged merely because one
    field matches -- only a full performance-event combination repeating
    verbatim is evidence of a generation loop (e.g. stand/look/nod/speak).
    A non-empty motion_action is required so two Clips that simply don't
    describe motion never match by coincidence.
    """
    if (
        packet is None
        or not spec.spatial_blocking
        or spec.clip_mode in {"BRIDGE", "HOLD", "TRANSITION"}
    ):
        return []
    history = packet.recent_accepted_clips
    if not history:
        return []
    previous_spec = history[-1].get("clip_spec") or {} if isinstance(history[-1], dict) else {}
    if previous_spec.get("clip_mode", "ACTION") in {"BRIDGE", "HOLD", "TRANSITION"}:
        return []
    previous_by_subject = {
        item.get("subject_index"): item
        for item in (previous_spec.get("spatial_blocking") or [])
        if isinstance(item, dict)
    }
    for current_item in spec.spatial_blocking:
        previous_item = previous_by_subject.get(current_item.subject_index)
        if previous_item is None or not current_item.motion_action:
            continue
        if (
            current_item.motion_action == (previous_item.get("motion_action") or "")
            and current_item.posture == (previous_item.get("posture") or "")
            and current_item.gaze_target == (previous_item.get("gaze_target") or "")
            and current_item.interaction_target == (previous_item.get("interaction_target") or "")
        ):
            return [
                f"CREATIVE_REPEATED_PERFORMANCE_COMBINATION_REVIEW: Subject "
                f"{current_item.subject_index} repeats an identical motion/posture/"
                "gaze/interaction combination from the previous approved Clip"
            ]
    return []


def validate_creative_quality(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    """Conservative, reviewable craft signals; never story authority."""
    if packet is None:
        return []
    history = packet.recent_accepted_clips
    warnings: list[str] = []
    previous_spec = (history[-1].get("clip_spec") or {}) if history else {}
    previous_shot = previous_spec.get("shot_intent") if isinstance(previous_spec, dict) else None
    recent_shots: list[dict[str, object]] = []
    for item in history[-4:]:
        shot = item.get("shot_intent") if isinstance(item, dict) else None
        if isinstance(shot, dict):
            recent_shots.append(shot)
    if spec.shot_intent is not None:
        warnings.extend(
            assess_shot_continuity(
                previous_shot if isinstance(previous_shot, dict) else None,
                spec.shot_intent,
                recent_shots=recent_shots,
            )
        )
    warnings.extend(
        assess_spatial_continuity(
            packet.previous_actual_ending_state,
            spec.spatial_blocking,
        )
    )
    if len(history) >= 2 and spec.dialogue_turns and spec.shot_intent is not None:
        prior_dialogue = sum(
            1
            for item in history[-3:]
            if isinstance(item, dict) and (item.get("clip_spec") or {}).get("dialogue_turns")
        )
        if prior_dialogue >= 2 and spec.shot_intent.camera_movement == "STATIC":
            warnings.append("CREATIVE_STATIC_CAMERA_OVER_DIALOGUE_RUN_REVIEW")
    word_count = sum(len(turn.text.split()) for turn in spec.dialogue_turns)
    if word_count >= 45 and not spec.information_change and not spec.relationship_change:
        warnings.append("CREATIVE_EXPOSITION_HEAVY_DIALOGUE_REVIEW")
    performance_text = " ".join(
        " ".join(
            str(getattr(turn, field, "") or "")
            for field in ("performance_intent", "listener_behavior", "body_action")
        )
        for turn in spec.dialogue_turns
    ).casefold()
    if any(phrase in performance_text for phrase in ("acts naturally", "reacts naturally", "behaves naturally")):
        warnings.append("CREATIVE_GENERIC_PERFORMANCE_DIRECTION_REVIEW")
    if len(spec.present_subject_keys) >= 2 and not spec.dialogue_turns and re.search(
        r"\b(?:stand|standing|idle|inactive)\b", spec.actions, re.IGNORECASE
    ):
        warnings.append("CREATIVE_REPEATED_INACTIVE_CHARACTER_REVIEW")
    # PR-4: long-form creative quality controls -- all advisory (WARNING
    # tier, this stage), never blocking.
    warnings.extend(detect_story_progress_stall(spec, packet))
    warnings.extend(detect_repeated_emotional_goal(spec, packet))
    warnings.extend(detect_near_duplicate_dialogue(spec, packet))
    warnings.extend(detect_repeated_performance_combination(spec, packet))
    return list(dict.fromkeys(warnings))


def validate_beat_events_proposal(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Validate proposed events against the backend-owned slot allocation.

    Event IDs are authoritative.  Titles are accepted only for compatibility
    with historical ClipSpec snapshots and are resolved against the same
    structured event table before validation.
    """
    if packet is None or (not spec.beat_events_advanced and not spec.beat_event_ids):
        return []
    plan = packet.beat_execution_plan or packet.beat_progress
    records = normalize_beat_events(
        (packet.current_beat or {}).get("required_event_records")
        or (packet.current_beat or {}).get("required_events", [])
    )
    if not records:
        return []
    by_id = {str(item["event_id"]): item for item in records}
    by_title = {_normalise_event(item["title"]): str(item["event_id"]) for item in records}
    proposed_ids = list(spec.beat_event_ids)
    if not proposed_ids:
        proposed_ids = [
            by_title.get(_normalise_event(item), str(item))
            for item in spec.beat_events_advanced
        ]
    errors: list[str] = []
    raw_allowed = plan.get("allowed_event_ids_this_clip")
    if raw_allowed:
        allowed_ids = {str(item) for item in raw_allowed}
    else:
        allowed_ids = {
            by_title.get(_normalise_event(item), str(item))
            for item in plan.get("allowed_events_this_clip", [])
        }
    required_ids = set(
        plan.get("required_event_ids")
        or by_id
    )
    for proposed_id in proposed_ids:
        if proposed_id not in required_ids or proposed_id not in by_id:
            errors.append(
                f"Proposed event '{proposed_id}' does not match any required event in current beat; "
                "BEAT_EVENT_ID_UNRESOLVED"
            )
        elif allowed_ids and proposed_id not in allowed_ids:
            errors.append(
                f"LLM_EVENT_OUTSIDE_CURRENT_SCHEDULE: proposed event '{proposed_id}' is reserved for a later clip slot"
            )
    if spec.beat_event_ids and spec.beat_events_advanced:
        expected_titles = tuple(by_id[item]["title"] for item in proposed_ids if item in by_id)
        if tuple(spec.beat_events_advanced) != expected_titles:
            errors.append("BEAT_EVENT_ID_TITLE_MISMATCH: structured event IDs do not match event titles")
    return errors


def validate_beat_pacing_proposal(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    """Ensure a planner cannot close a Beat before its authored minimum."""

    if packet is None:
        return []
    plan = packet.beat_execution_plan or packet.beat_progress
    accepted = int(plan.get("accepted_clip_count", 0) or 0)
    minimum = plan.get("min_clip_budget")
    if minimum is None:
        minimum = plan.get("beat_min_clips")
    if minimum is None:
        return []
    claims_exit = bool(
        (packet.exit_state or {}).get("exit_condition_met")
        or packet.clip_planning_envelope.get("exit_condition_met")
        or any(token in spec.ending_state.casefold() for token in ("exit condition met", "beat complete"))
    )
    if claims_exit and accepted < int(minimum):
        return [
            "BEAT_UNDER_MIN_BUDGET: planner proposal claims Beat completion before minimum clip budget",
            "EARLY_BEAT_EXIT: planner proposal claims Beat completion before minimum clip budget"
        ]
    remaining = plan.get("required_events_remaining", [])
    records = normalize_beat_events(
        (packet.current_beat or {}).get("required_event_records")
        or (packet.current_beat or {}).get("required_events", [])
    )
    by_title = {_normalise_event(item["title"]): str(item["event_id"]) for item in records}
    proposed = set(spec.beat_event_ids) or {
        by_title.get(_normalise_event(item), str(item))
        for item in spec.beat_events_advanced
    }
    allowed = set(plan.get("allowed_event_ids_this_clip") or ())
    if not allowed:
        allowed = {
            by_title.get(_normalise_event(item), str(item))
            for item in plan.get("allowed_events_this_clip", [])
        }
    schedule_is_authoritative = bool(
        plan.get("schedule_version") or plan.get("current_scheduled_unit")
    )
    if (schedule_is_authoritative or allowed) and proposed - allowed:
        return ["LLM_EVENT_OUTSIDE_CURRENT_SCHEDULE: proposal exceeds the current execution slot"]
    if len(proposed) > 2 and len(remaining) > len(proposed):
        return [
            "EVENT_DENSITY_TOO_HIGH: one Clip proposal advances too many required Beat events"
        ]
    return []


def _normalise_event(value: object) -> str:
    return " ".join(str(value).casefold().split())


def validate_voice_identity_language(spec: ClipSpec) -> list[str]:
    """Reject creative output that attempts to redefine locked voice timbre."""

    text = " ".join((spec.audio, *(turn.text for turn in spec.dialogue_turns))).casefold()
    forbidden = ("timbre", "vocal age", "pitch range", "resonance", "deeper voice", "higher voice")
    return [
        "VOICE_IDENTITY_REDEFINITION: ClipSpec may describe delivery but not redefine locked voice identity"
    ] if any(term in text for term in forbidden) else []


def validate_silent_audio_contract(spec: ClipSpec) -> list[str]:
    """Keep silent clips silent at the structured production boundary."""
    if not spec.is_silent:
        return []
    errors: list[str] = []
    if spec.first_speaker is not None or spec.last_speaker is not None:
        errors.append("SILENT_CLIP_HAS_ACTIVE_SPEAKER: silent clips cannot have active speakers")
    if spec.dialogue_turns:
        errors.append("SILENT_CLIP_HAS_DIALOGUE: silent clips cannot contain dialogue turns")
    if spec.intentional_vocal_events:
        errors.append("SILENT_CLIP_VOCAL_EVENT: intentional vocal events must be empty")
    errors.extend(validate_silent_text_audio(spec))
    return errors


def validate_ending_consistency(spec: ClipSpec) -> list[str]:
    if spec.planned_ending_state is None:
        return []
    ending = spec.planned_ending_state.model_dump(mode="json")
    return validate_ending_state_consistency(
        speech_mode="DIALOGUE" if spec.dialogue_turns else "SILENT",
        dialogue_turns=[turn.model_dump(mode="json") for turn in spec.dialogue_turns],
        ending_state=ending,
        bindings=spec.bindings,
    )


def validate_story_identity_labels(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    """Reject authority declarations without banning normal story language.

    Beat/scene words are ordinary creative vocabulary.  Only explicit
    hierarchy declarations are invalid because the compiler, not the LLM,
    owns story position.
    """

    if packet is None or not packet.current_beat:
        return []
    text = " ".join((spec.purpose, spec.story_intent, spec.ending_state)).casefold()
    beat_id = str(packet.current_beat.get("id") or "").casefold()
    sequence = packet.current_beat.get("sequence_number")
    # LF2-R4T-F13: "execute (the) beat" with no attached number is harmless
    # metalinguistic wording (typically echoed from operator creative_direction
    # phrasing, e.g. "advance the Beat event...") -- it claims no identity,
    # number, or completion. execution_contract.compile_llm_proposal already
    # sanitizes this exact phrase out of purpose/story_intent/ending_state
    # before this validator ever runs, so a real replan is never spent on it.
    # A NUMBERED "beat 3"-style claim is a genuine authority assertion and
    # stays hard-blocking below (the numbered_beats check).
    authority_patterns = (
        r"\b(?:current|this|next)\s+beat\s*(?:is|:|=)",
        r"\bbeat\s+(?:id|number)\s*[:=]",
        r"\bmove\s+to\s+the\s+next\s+beat\b",
        r"\bthis\s+is\s+(?:now\s+)?beat\b",
        r"\b(?:act|scene)\s+(?:id|number)\s*[:=]",
    )
    if any(re.search(pattern, text) for pattern in authority_patterns):
        return ["STORY_POSITION_AUTHORITY_MISMATCH: ClipSpec prose contains a story identity declaration"]
    # A numbered "beat N" claim is a genuine authority assertion regardless
    # of whether N happens to match the actual current Beat -- the LLM has
    # no business asserting a Beat number in prose at all (identity/position
    # is compiler-owned), so this blocks on presence, not just mismatch.
    numbered_beats = re.findall(r"\b(?:execute\s+)?beat\s*[-_:# ]?\s*(\d+)\b", text)
    if numbered_beats:
        if sequence is not None and any(str(sequence) != value for value in numbered_beats):
            return ["STORY_POSITION_AUTHORITY_MISMATCH: ClipSpec prose contains a different Beat number"]
        return ["STORY_POSITION_AUTHORITY_MISMATCH: ClipSpec prose contains a Beat number declaration"]
    compact_ids = re.findall(r"\bB\s*[-_]?\s*(\d+)\b", text, flags=re.IGNORECASE)
    current_suffix = re.search(r"(?:beat|b)\s*[-_]?\s*(\d+)\b", beat_id, flags=re.IGNORECASE)
    if compact_ids and (
        current_suffix is None
        or any(value != current_suffix.group(1) for value in compact_ids)
    ):
        return ["STORY_POSITION_AUTHORITY_MISMATCH: ClipSpec prose contains a different Beat ID"]
    if beat_id and beat_id in text:
        return ["STORY_POSITION_AUTHORITY_MISMATCH: ClipSpec must not author Beat identity"]
    return []


def validate_meaningful_clip_purpose(spec: ClipSpec) -> list[str]:
    """Reject schema labels accidentally persisted as creative purpose."""
    normalized = " ".join(spec.purpose.casefold().split())
    placeholders = {"clipspec", "clip", "video", "candidate", "none", "unknown"}
    if (
        not normalized
        or normalized in placeholders
        or normalized.startswith("execute beat ")
        or normalized.startswith("execute beat:")
        or normalized.startswith("execute clip ")
        or normalized in {"continue scene", "cinematic continuation", "character moves forward"}
    ):
        return ["GENERIC_OR_MISSING_CLIP_PURPOSE: Clip purpose must be semantic creative data"]
    return []


# LF2-R4T-F14-Q2P-R2: real-Qwen evidence surfaced an accepted transcript
# whose entire dialogue turn was the literal template marker
# "[Response to reveal]" -- syntactically valid text that passed every
# existing structural check (it is a real, non-empty string within the
# length bound) but is not real creative content. Deliberately narrow and
# structural, not a keyword list or an LLM judge: a turn is only rejected
# when its ENTIRE stripped text is one bracket/angle-bracket-wrapped span
# with nothing outside it, or is exactly "TODO". A bracket embedded inside
# a real sentence ("I wrote [REDACTED] in the notebook.") always has real
# text outside the brackets and is never touched by this rule.
_PLACEHOLDER_WHOLE_TURN_RE = re.compile(r"^[\[<].*[\]>]$", re.DOTALL)


def _is_placeholder_dialogue_text(text: str) -> bool:
    normalized = text.strip()
    if not normalized:
        return False
    if normalized.casefold() == "todo":
        return True
    return bool(_PLACEHOLDER_WHOLE_TURN_RE.match(normalized))


def validate_dialogue_placeholder_content(spec: ClipSpec) -> list[str]:
    """Reject a dialogue turn (ordinary, or an unmaterialized DialogueArc
    proposal's own turns) whose entire text is a template/placeholder
    marker rather than real spoken content. Runs on any ``ClipSpec``
    passed through ``validate_clip_quality`` -- including
    ``ARC_UNDERFILL_REPAIR`` output, which goes through the same call, so
    no separate check is needed there.
    """
    issues: list[str] = []
    for turn in spec.dialogue_turns:
        if _is_placeholder_dialogue_text(turn.text):
            issues.append(
                f"DIALOGUE_PLACEHOLDER_CONTENT: dialogue_turns order={turn.order} "
                f"is a template placeholder, not real dialogue: {turn.text.strip()!r}"
            )
    raw_arc = getattr(spec, "_dialogue_arc_proposal", None)
    if isinstance(raw_arc, dict):
        for turn in raw_arc.get("turns") or ():
            if not isinstance(turn, dict):
                continue
            text = str(turn.get("text") or "")
            if _is_placeholder_dialogue_text(text):
                issues.append(
                    f"DIALOGUE_PLACEHOLDER_CONTENT: dialogue_arc_proposal turn "
                    f"order={turn.get('order')} is a template placeholder, not real "
                    f"dialogue: {text.strip()!r}"
                )
    return issues


def validate_story_alignment(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    """Require a concrete production unit, not an ungrounded Beat exit claim."""
    if packet is None or not packet.current_beat:
        return []
    envelope = packet.beat_execution_plan or packet.beat_progress
    remaining = envelope.get("required_events_remaining", [])
    if spec.clip_mode in {"BRIDGE", "HOLD"}:
        justified = any(
            bool(value and str(value).strip())
            for value in (spec.emotional_goal, spec.relationship_change, spec.information_change, spec.subtext)
        )
        return [] if justified else [
            "STORY_ALIGNMENT_NO_PROGRESS: BRIDGE/HOLD requires an explicit dramatic justification"
        ]
    # A silent/action bridge is allowed only when it declares its mode.
    if (
        remaining
        and not spec.beat_events_advanced
        and spec.clip_mode == "ACTION"
        and not any(
            bool(value and str(value).strip())
            for value in (spec.emotional_goal, spec.relationship_change, spec.information_change, spec.subtext)
        )
    ):
        return [
            "STORY_ALIGNMENT_NO_PROGRESS: ACTION Clip must advance a remaining Beat event or declare a meaningful state change"
        ]
    return []


def validate_execution_prompt_temporal_leak(
    prompt: str,
    packet: StoryPacket | None,
) -> list[str]:
    """Check only the executable prompt, never the advisory StoryPacket."""
    if packet is None or not prompt.strip():
        return []
    envelope = packet.clip_planning_envelope or {}
    if bool(envelope.get("temporal_transition_authorized", False)):
        return []
    current = EnvironmentContinuityState.from_mapping(
        packet.current_temporal_authority or envelope.get("current_temporal_state") or {}
    )
    current_text = " ".join(
        value.casefold()
        for value in (current.time_of_day, current.lighting_phase)
        if value
    )
    # "comet" is a story subject, not a lighting/time phase.  It must remain
    # legal in the current astronomy beat as long as the clip does not advance
    # the scene into night or another unauthorized lighting phase.
    phases = ("night", "moonlit", "starlit", "twilight", "sunset")
    leaked = [
        term
        for term in phases
        if re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", prompt.casefold())
        and term not in current_text
    ]
    if leaked:
        return [
            "FUTURE_TEMPORAL_CONTEXT_LEAK: executable prompt contains unauthorized phases: "
            + ", ".join(sorted(set(leaked)))
        ]
    return []


class ClipQualityGateError(ValueError):
    """Raised when a ClipSpec violates a non-negotiable production rule."""


@dataclass(frozen=True, slots=True)
class QualityGateStageResult:
    status: str  # "PASS", "WARNING", "BLOCKING"
    issues: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class QualityGateReport:
    passed: bool
    stages: dict[str, QualityGateStageResult]
    warnings: tuple[str, ...]
    risk_scores: dict[str, float]

    @property
    def hard_errors(self) -> list[str]:
        errors: list[str] = []
        for stage in self.stages.values():
            if stage.status == "BLOCKING":
                errors.extend(stage.issues)
        return errors


def validate_story_semantic(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    errors: list[str] = []
    if packet is not None:
        # A. 檢查對話 turn 所使用的角色是否為 Reference Preset 中允許的有效 Speakers
        valid = set(packet.valid_speakers)
        if valid:
            for turn in spec.dialogue_turns:
                if turn.speaker_key not in valid:
                    errors.append(
                        f"Dialogue speaker '{turn.speaker_key}' is not allowed. "
                        f"Valid speakers in preset: {list(valid)}"
                    )
            for binding in spec.bindings:
                if binding.speaker_key not in valid:
                    errors.append(
                        f"Bound speaker '{binding.speaker_key}' is not active in reference preset."
                    )
    return errors


def validate_character_knowledge(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    errors: list[str] = []
    if packet is not None and packet.story_memory:
        knowledge = packet.story_memory.get("character_knowledge", {})
        if isinstance(knowledge, dict):
            for turn in spec.dialogue_turns:
                char_rules = knowledge.get(turn.speaker_key) or knowledge.get(
                    turn.speaker_key.lower()
                )
                if isinstance(char_rules, dict):
                    unknowns = char_rules.get("unknown", [])
                    for fact in unknowns:
                        if isinstance(fact, str) and fact.lower() in turn.text.lower():
                            errors.append(
                                f"Character {turn.speaker_key} violated knowledge boundaries: "
                                f"spoke about unresolved secret fact '{fact}'"
                            )
    return errors


def validate_speaker_binding(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    errors: list[str] = []
    known_speakers = {binding.speaker_key for binding in spec.bindings}

    # 對話秩序與 Speaker 對應
    for turn in spec.dialogue_turns:
        if turn.speaker_key not in known_speakers:
            errors.append(
                "DIALOGUE_SPEAKER_UNRESOLVED: "
                f"turn {turn.order} uses unbound speaker {turn.speaker_key}"
            )

    # 重複綁定約束
    audio_slots = [binding.audio_slot_index for binding in spec.bindings]
    if len(audio_slots) != len(set(audio_slots)):
        errors.append("Multiple characters cannot share the same Audio reference slot index")

    subject_indexes = [binding.subject_index for binding in spec.bindings]
    if len(subject_indexes) != len(set(subject_indexes)):
        errors.append("Multiple characters cannot share the same visual Subject index")

    return errors


def validate_present_subject_consistency(spec: ClipSpec) -> list[str]:
    """B2-R1E: detect a bound-but-excluded character referenced by name in
    ``purpose``/``story_intent`` as though physically present in this Clip,
    BEFORE H3 prompt compilation. This mirrors
    ``h3_execution_prompt._reject_absent_character_identity_leak``'s
    whole-word, case-insensitive label matching, but surfaces the
    contradiction as an earlier, repairable ``PRESENCE_CONSISTENCY``
    quality-gate finding (reason code ``PRESENCE_REFERENCE_CONFLICT``)
    instead of only a terminal compile-time rejection. The compiler's own
    absent-character guard is unchanged and remains the final barrier
    (defense in depth) -- see B2-R1D `root_cause.md`/`minimal_fix_plan.md`.

    Only operates on KNOWN, BOUND characters (``spec.bindings``): an unknown/
    unbound name is a structurally different failure already handled by
    ``validate_speaker_binding`` and is never legitimized here.

    Deliberately does NOT fire when ``present_subject_keys`` is empty (the
    schema's own full-roster default has not been resolved yet at this
    point in some call paths) and does NOT fire for a binding with no
    ``character_label`` to match against.
    """
    if not spec.present_subject_keys:
        return []
    present = set(spec.present_subject_keys)
    absent_bindings = [
        binding for binding in spec.bindings if binding.speaker_key not in present
    ]
    if not absent_bindings:
        return []
    haystack = " ".join((spec.purpose, spec.story_intent))
    errors: list[str] = []
    for binding in absent_bindings:
        label = binding.character_label
        if not label:
            continue
        if re.search(rf"\b{re.escape(label)}\b", haystack, re.IGNORECASE):
            errors.append(
                "PRESENCE_REFERENCE_CONFLICT: purpose/story_intent references "
                f"'{label}' as though physically present, but present_subject_keys "
                f"excludes speaker_key={binding.speaker_key!r}. Include this Subject "
                "in present_subject_keys if they are visually present anywhere in "
                "this Clip, or remove/rephrase the reference if they are genuinely "
                "absent/offscreen for the entire Clip."
            )
    return errors


def validate_cross_clip_continuity(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    """Validate cross-clip physical and semantic continuity against previous approved ending."""
    if packet is None:
        return []
    clip_index = packet.clip_index
    if clip_index is not None and clip_index <= 1:
        return []
    history = packet.recent_accepted_clips or packet.canonical_history
    if not history:
        return []
    prev = history[-1]
    prev_ending = prev.get("actual_ending_state") or prev.get("ending_state") or {}
    prev_ending_str = (
        str(prev_ending) if isinstance(prev_ending, str) else str(prev_ending) if isinstance(prev_ending, dict) else ""
    )
    prev_actions_str = str(prev.get("actions", ""))
    errors: list[str] = validate_same_scene_continuity(
        EnvironmentContinuityState.from_mapping(prev_ending),
        " ".join((spec.continuity, spec.actions, spec.style)),
    )

    # 1. Motion Continuity Reset Check:
    motion_exit_indicators = [
        "moving out", "walking out", "exits the frame", "exiting the frame",
        "stepping forward", "steps forward out", "begins to walk out",
    ]
    prev_ended_in_motion = any(
        ind in prev_ending_str.casefold() or ind in prev_actions_str.casefold()
        for ind in motion_exit_indicators
    )

    if prev_ended_in_motion:
        static_reset_indicators = [
            "stands still, looking out", "remains standing still",
            "stands still at the lookout", "standing still, looking at",
        ]
        curr_actions_lower = spec.actions.casefold()
        curr_continuity_lower = spec.continuity.casefold()
        if any(ind in curr_actions_lower or ind in curr_continuity_lower for ind in static_reset_indicators):
            errors.append(
                "CROSS_CLIP_CONTINUITY: Previous clip ended with character in motion/exiting frame, "
                "but new ClipSpec resets to a static standing/looking pose without scene transition."
            )

    # 2. Time-of-Day Discontinuity Check within same scene:
    is_same_scene = (
        packet.current_scene.get("title") == prev.get("scene_title")
        if packet.current_scene and prev.get("scene_title")
        else True
    )
    if is_same_scene and "night" in prev_ending_str.casefold() and any(
        t in spec.actions.casefold() or t in spec.style.casefold() for t in ["sunset", "morning", "afternoon"]
    ):
        errors.append(
            "CROSS_CLIP_CONTINUITY: Unmotivated time-of-day jump from night to daytime within continuous scene."
        )

    return errors


def validate_intra_clip_temporal_continuity(
    spec: ClipSpec, packet: StoryPacket | None
) -> list[str]:
    """Prevent an unauthorized episode-scale lighting jump inside one Clip."""
    if packet is None:
        return []
    envelope = packet.clip_planning_envelope or {}
    current = EnvironmentContinuityState.from_mapping(
        packet.current_temporal_authority or envelope.get("current_temporal_state") or {}
    )
    planned = spec.planned_ending_state
    ending = EnvironmentContinuityState.from_mapping(
        planned.environment_state if planned is not None else {}
    )
    if bool(envelope.get("temporal_transition_authorized", False)):
        return []
    errors: list[str] = []
    if current.time_of_day and ending.time_of_day and current.time_of_day.casefold() != ending.time_of_day.casefold():
        errors.append(
            f"INTRA_CLIP_TEMPORAL_BREAK: ending time_of_day {ending.time_of_day} conflicts with current {current.time_of_day}"
        )
    if current.lighting_phase and ending.lighting_phase and current.lighting_phase.casefold() != ending.lighting_phase.casefold():
        errors.append(
            f"INTRA_CLIP_TEMPORAL_BREAK: ending lighting_phase {ending.lighting_phase} conflicts with current {current.lighting_phase}"
        )
    current_text = " ".join(
        value for value in (current.time_of_day, current.lighting_phase) if value
    ).casefold()
    clip_text = " ".join(
        (spec.style, spec.actions, spec.continuity, spec.ending_state)
    ).casefold()
    # A comet may be discussed or studied during golden hour.  Only actual
    # temporal/lighting terms belong in this gate.
    future_terms = ("sunset", "twilight", "night", "moonlit", "starlit")
    current_terms = {term for term in future_terms if term in current_text}
    leaked = [term for term in future_terms if term in clip_text and term not in current_terms]
    if leaked:
        errors.append("FUTURE_TEMPORAL_CONTEXT_LEAK: " + ", ".join(sorted(set(leaked))))
    return errors


def validate_continuity(spec: ClipSpec, packet: StoryPacket | None) -> list[str]:
    errors: list[str] = []
    if packet is not None:
        clip_index = packet.clip_index
        if clip_index is None:
            # 嘗試從 recent_accepted_clips 長度推算
            history = packet.canonical_history
            clip_index = len(history) + 1

        if isinstance(clip_index, int) and clip_index > 1:
            # 延續 clip 必須宣告 continuity 區塊
            if not spec.continuity.strip():
                errors.append(
                    "Continuation clips must include a valid continuity description block"
                )
            # 檢查 canonical history 是否有上一 clip 記錄
            if not packet.canonical_history:
                errors.append("Continuation clip lacks canonical history authority")
            # 執行結構化跨鏡頭連續性檢查
            cross_errors = validate_cross_clip_continuity(spec, packet)
            errors.extend(cross_errors)
    return errors


def validate_timing_density(spec: ClipSpec) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings = []

    dialogue_chars = sum(len(turn.text) for turn in spec.dialogue_turns)

    # 5 秒短片的合理密度檢查
    if dialogue_chars > 350:
        warnings.append("Dialogue density is very high; verify speech timing before render")
    elif dialogue_chars > 200:
        warnings.append("Dialogue density is high; ensure speech timing is achievable")

    # 動作複雜度與鏡頭複雜度檢查
    if len(spec.actions) > 500:
        warnings.append("Staging actions detail is highly complex")

    return errors, warnings


def validate_prompt_contract(spec: ClipSpec) -> list[str]:
    errors: list[str] = []
    serialized = " ".join(
        [
            spec.purpose,
            spec.story_intent,
            spec.style,
            spec.continuity,
            spec.camera,
            spec.actions,
            spec.audio,
            spec.ending_state,
            *(turn.text for turn in spec.dialogue_turns),
        ]
    ).lower()

    # 禁止 LLM 擅自包含 raw workflow node ID 或硬體載入標識
    for marker in ("class_type", "node_id", "safetensors", "/mnt/", "latent path", "subprocess"):
        if marker in serialized:
            errors.append(f"ClipSpec contains forbidden raw prompt token: {marker}")

    # PR-1: removed a dead, character-name-hardcoded no-op that never
    # appended an error. Identity/reference/speaker resolution never
    # derives from HorizontalZone anywhere in production code (subject_index
    # on SpatialBlockingIntent is a reference selector, not identity --
    # see production/director.py); that structural separation is the real
    # enforcement, not a prose heuristic.

    return errors


def validate_clip_spec_bounds(spec: ClipSpec) -> list[str]:
    """Keep planner output bounded before it reaches the prompt compiler."""
    limits = {
        "purpose": 320,
        "story_intent": 800,
        "style": 1000,
        "continuity": 1000,
        "camera": 700,
        "actions": 1400,
        "audio": 900,
        "ending_state": 700,
    }
    errors = [
        f"CLIPSPEC_FIELD_TOO_LONG: {name} exceeds {limit} characters"
        for name, limit in limits.items()
        if len(str(getattr(spec, name))) > limit
    ]
    if len(spec.dialogue_turns) > 6:
        errors.append("CLIPSPEC_DIALOGUE_TURN_LIMIT: at most six turns fit a short Clip")
    # Dialogue density is intentionally a warning in the timing stage. Older
    # authored material can contain a longer line, and rejecting it here
    # would turn a reviewable timing concern into a schema failure.
    if len(spec.beat_events_advanced) > 2:
        errors.append("EVENT_DENSITY_TOO_HIGH: at most two Beat events may be proposed per Clip")
    return errors


def validate_clip_quality(
    spec: ClipSpec,
    packet: StoryPacket | None = None,
    *,
    effective_new_footage_sec: float | None = None,
) -> QualityGateReport:
    stages: dict[str, QualityGateStageResult] = {}

    # 1. SCHEMA
    stages["SCHEMA"] = QualityGateStageResult(status="PASS", issues=())

    purpose_errors = validate_meaningful_clip_purpose(spec)
    stages["CLIP_PURPOSE"] = QualityGateStageResult(
        status="BLOCKING" if purpose_errors else "PASS", issues=tuple(purpose_errors)
    )

    placeholder_errors = validate_dialogue_placeholder_content(spec)
    stages["DIALOGUE_PLACEHOLDER_CONTENT"] = QualityGateStageResult(
        status="BLOCKING" if placeholder_errors else "PASS", issues=tuple(placeholder_errors)
    )

    bounds_errors = validate_clip_spec_bounds(spec)
    stages["CLIPSPEC_BOUNDS"] = QualityGateStageResult(
        status="BLOCKING" if bounds_errors else "PASS", issues=tuple(bounds_errors)
    )

    # Direct ClipSpec validation remains useful for lightweight authoring
    # previews.  Production planning attaches the structured ending first;
    # only then is completeness a render-blocking contract.
    ending_errors = (
        validate_planned_ending_state(spec, packet)
        if spec.planned_ending_state is not None
        else []
    )
    stages["ENDING_EVIDENCE"] = QualityGateStageResult(
        status="BLOCKING" if ending_errors else "PASS", issues=tuple(ending_errors)
    )

    # 2. STORY_SEMANTIC
    semantic_errors = validate_story_semantic(spec, packet)
    stages["STORY_SEMANTIC"] = QualityGateStageResult(
        status="BLOCKING" if semantic_errors else "PASS", issues=tuple(semantic_errors)
    )

    # 3. CHARACTER_KNOWLEDGE
    knowledge_errors = validate_character_knowledge(spec, packet)
    stages["CHARACTER_KNOWLEDGE"] = QualityGateStageResult(
        status="BLOCKING" if knowledge_errors else "PASS", issues=tuple(knowledge_errors)
    )

    # 4. SPEAKER_BINDING
    speaker_errors = list(validate_speaker_binding(spec, packet))
    if spec.dialogue_turns:
        orders = [turn.order for turn in spec.dialogue_turns]
        if orders != list(range(1, len(orders) + 1)):
            speaker_errors.append("Dialogue turn orders must be contiguous starting from 1")
        if spec.first_speaker is None or spec.last_speaker is None:
            speaker_errors.append("Dialogue clips must declare first and last speakers")
    stages["SPEAKER_BINDING"] = QualityGateStageResult(
        status="BLOCKING" if speaker_errors else "PASS", issues=tuple(speaker_errors)
    )

    silent_errors = validate_silent_audio_contract(spec)
    stages["SILENT_AUDIO"] = QualityGateStageResult(
        status="BLOCKING" if silent_errors else "PASS", issues=tuple(silent_errors)
    )

    dialogue_leak_findings = find_dialogue_leaks(
        proposal_fields=spec.model_dump(mode="json"),
        dialogue_turns=[turn.model_dump(mode="json") for turn in spec.dialogue_turns],
    )
    stages["DIALOGUE_FREEFORM_LEAK"] = QualityGateStageResult(
        status="BLOCKING" if dialogue_leak_findings else "PASS",
        issues=tuple(
            f"DIALOGUE_TEXT_IN_FREEFORM_FIELD: field={item['field']!r} "
            f"offending_text={item['offending_text']!r} "
            f"dialogue_turn_order={item['dialogue_turn_order']!r}"
            for item in dialogue_leak_findings
        ),
    )

    ending_consistency_errors = validate_ending_consistency(spec)
    stages["ENDING_CONSISTENCY"] = QualityGateStageResult(
        status="BLOCKING" if ending_consistency_errors else "PASS",
        issues=tuple(ending_consistency_errors),
    )

    presence_consistency_errors = validate_present_subject_consistency(spec)
    stages["PRESENCE_CONSISTENCY"] = QualityGateStageResult(
        status="BLOCKING" if presence_consistency_errors else "PASS",
        issues=tuple(presence_consistency_errors),
    )

    # 5. CONTINUITY
    continuity_errors = validate_continuity(spec, packet)
    stages["CONTINUITY"] = QualityGateStageResult(
        status="BLOCKING" if continuity_errors else "PASS", issues=tuple(continuity_errors)
    )

    creative_quality_warnings = validate_creative_quality(spec, packet)
    stages["CREATIVE_QUALITY"] = QualityGateStageResult(
        status="WARNING" if creative_quality_warnings else "PASS",
        issues=tuple(creative_quality_warnings),
    )

    intra_temporal_errors = validate_intra_clip_temporal_continuity(spec, packet)
    stages["INTRA_CLIP_TEMPORAL"] = QualityGateStageResult(
        status="BLOCKING" if intra_temporal_errors else "PASS",
        issues=tuple(intra_temporal_errors),
    )

    repetition_errors = detect_scheduled_unit_repetition(spec, packet)
    repetition_errors.extend(detect_micro_action_repetition(spec, packet))
    repetition_errors.extend(detect_recent_dialogue_repetition(spec, packet))
    proposal_errors = validate_beat_events_proposal(spec, packet)
    progression_errors = repetition_errors + proposal_errors
    progression_errors.extend(validate_story_alignment(spec, packet))
    progression_errors.extend(validate_story_identity_labels(spec, packet))
    pacing_errors = validate_beat_pacing_proposal(spec, packet)
    progression_errors.extend(pacing_errors)
    stages["STORY_PROGRESSION"] = QualityGateStageResult(
        status="BLOCKING" if progression_errors else "PASS",
        issues=tuple(progression_errors),
    )

    # 6. TIMING_DENSITY
    density_errors, density_warnings = validate_timing_density(spec)
    timing_budget = None
    if effective_new_footage_sec is None and packet is not None:
        runtime = packet.episode_runtime_plan
        role = str(packet.workflow_role or "CONTINUE").upper()
        key = (
            "start_effective_duration_sec"
            if role == "START"
            else "continuation_effective_duration_sec"
        )
        value = runtime.get(key)
        if isinstance(value, (int, float)) and value > 0:
            effective_new_footage_sec = float(value)
    if effective_new_footage_sec is None and packet is not None:
        envelope = packet.speech_production_envelope or {}
        value = envelope.get("effective_new_footage_sec")
        if isinstance(value, (int, float)) and value > 0:
            effective_new_footage_sec = float(value)
    if effective_new_footage_sec is not None:
        timing_budget = build_dialogue_timing_budget(
            spec, effective_new_footage_sec=effective_new_footage_sec
        )
        word_count = sum(
            int(item["word_count"]) for item in timing_budget.per_turn_estimates
        )
        density_warnings.append(
            f"DialogueTimingBudget: available={timing_budget.available_speech_sec:.3f}s "
            f"estimated={timing_budget.estimated_speech_sec:.3f}s words={word_count}"
        )
        if timing_budget.status == "BLOCK" and not COMPILER_OWNS_TIMING.get():
            density_errors.extend(timing_budget.codes)
    boundary_warnings = []
    if spec.dialogue_turns:
        if spec.silent_tail_seconds == 0 and spec.last_speaker != spec.first_speaker:
            boundary_warnings.append("Speaker boundary has no planned silent tail")
        if len(spec.dialogue_turns) >= 4 and not spec.silent_head_seconds:
            boundary_warnings.append("Rapid dialogue alternation has no planned silent head")

    timing_issues = list(density_errors) + list(density_warnings) + boundary_warnings
    timing_status = "PASS"
    if timing_issues:
        timing_status = "BLOCKING" if density_errors else "WARNING"
    stages["TIMING_DENSITY"] = QualityGateStageResult(
        status=timing_status, issues=tuple(timing_issues)
    )

    # 7. PROMPT_CONTRACT
    contract_errors = validate_prompt_contract(spec)
    stages["PROMPT_CONTRACT"] = QualityGateStageResult(
        status="BLOCKING" if contract_errors else "PASS", issues=tuple(contract_errors)
    )

    voice_errors = validate_voice_identity_language(spec)
    stages["VOICE_AUTHORITY"] = QualityGateStageResult(
        status="BLOCKING" if voice_errors else "PASS", issues=tuple(voice_errors)
    )

    # 8. WORKFLOW_READINESS
    readiness_errors: list[str] = []
    if packet is not None and not packet.valid_speakers:
        readiness_errors.append("No valid speakers resolved in production context")
    if spec.dialogue_turns and not spec.bindings:
        readiness_errors.append("Spoken dialogue is active but bindings are empty")
    stages["WORKFLOW_READINESS"] = QualityGateStageResult(
        status="BLOCKING" if readiness_errors else "PASS", issues=tuple(readiness_errors)
    )

    has_blocking = any(stage.status == "BLOCKING" for stage in stages.values())
    passed = not has_blocking
    warnings = list(density_warnings) + boundary_warnings + creative_quality_warnings

    dialogue_chars = sum(len(turn.text) for turn in spec.dialogue_turns)
    density = min(1.0, dialogue_chars / 420.0)
    complexity = min(1.0, (len(spec.actions) + len(spec.camera)) / 360.0)

    return QualityGateReport(
        passed=passed,
        stages=stages,
        warnings=tuple(warnings),
        risk_scores={
            "dialogue_density": round(density, 3),
            "visual_complexity": round(complexity, 3),
            "speaker_risk": 1.0 if not spec.dialogue_turns else 0.0,
        },
    )


def assert_clip_quality(spec: ClipSpec, packet: StoryPacket | None = None) -> QualityGateReport:
    report = validate_clip_quality(spec, packet)
    if not report.passed:
        blocking_issues: list[str] = []
        for _stage_name, stage in report.stages.items():
            if stage.status == "BLOCKING":
                blocking_issues.extend(stage.issues)
        raise ClipQualityGateError("; ".join(blocking_issues))
    return report
