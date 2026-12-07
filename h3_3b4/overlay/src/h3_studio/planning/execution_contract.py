"""Compile creative planner data into a backend-authoritative ClipSpec."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from h3_studio.planning.schemas import (
    ClipSpec,
    ExecutableClipSpec,
    LLMClipProposal,
    StoryPacket,
)
from h3_studio.production.speaker_binding import (
    DialogueTurn,
    SpeakerBinding,
    build_identity_resolution_map,
    resolve_character_identity,
)
from h3_studio.story.speech_authority import (
    SpeechRequirement,
    assert_speech_requirement_satisfied,
    resolved_speech_requirement_from_payload,
)
from h3_studio.story.structured_events import normalize_beat_events


def _packet_speech_requirement(packet: StoryPacket) -> SpeechRequirement:
    return resolved_speech_requirement_from_payload(packet.speech_requirement)

# LF2-R4T-F13: "execute (the) beat"/"advance the beat event" with no
# attached number is harmless metalinguistic wording an operator's
# creative_direction (or the model itself) can echo into free-text fields --
# it claims no Beat identity, number, or completion, unlike the genuinely
# dangerous numbered/declarative forms quality_gate.validate_story_identity_labels
# still blocks. Strip it deterministically here so a real replan is never
# spent on wording alone. Live-run evidence: "Execute the beat event 'Alberto
# enters...'" in a proposal's purpose field.
_SOFT_AUTHORITY_WORDING_RE = re.compile(
    # (?!\s*\d) -- never strip a NUMBERED claim ("Execute Beat 1"); that is
    # a genuine hierarchy assertion and must stay hard-blocking below.
    r"\b(?:execute|advance)\s+(?:the\s+)?beat(?:\s+event)?\b(?!\s*\d)\s*", re.IGNORECASE
)
_EVENT_ID_WORDING_RE = re.compile(r"\bevent-\d+\s*", re.IGNORECASE)


def _sanitize_soft_authority_wording(payload: dict[str, Any]) -> None:
    for field in ("purpose", "story_intent", "ending_state", "actions"):
        value = payload.get(field)
        if isinstance(value, str):
            cleaned = _SOFT_AUTHORITY_WORDING_RE.sub("", value)
            cleaned = _EVENT_ID_WORDING_RE.sub("", cleaned)
            payload[field] = re.sub(r"\s{2,}", " ", cleaned).strip()
    scene_plan = payload.get("scene_director_plan")
    if isinstance(scene_plan, dict):
        for k, v in list(scene_plan.items()):
            if isinstance(v, str):
                scene_plan[k] = re.sub(r"\s{2,}", " ", _EVENT_ID_WORDING_RE.sub("", v)).strip()
    elif hasattr(scene_plan, "model_copy") and hasattr(scene_plan, "model_fields"):
        updates = {}
        for k in getattr(scene_plan, "model_fields", {}):
            v = getattr(scene_plan, k, None)
            if isinstance(v, str) and _EVENT_ID_WORDING_RE.search(v):
                updates[k] = re.sub(r"\s{2,}", " ", _EVENT_ID_WORDING_RE.sub("", v)).strip()
        if updates and scene_plan is not None:
            payload["scene_director_plan"] = scene_plan.model_copy(update=updates)


# LF2-R4T-F13 section H: the backend already owns SpeechContract.mode /
# silent_head / silent_tail / dialogue_turns / intentional_vocal_events
# deterministically -- the LLM restating any of that as prose in the audio
# field is meaningless and, per this session's live evidence, sometimes an
# early symptom of the model treating "audio" as a place to narrate speech
# events rather than describe ambience. Strip it so the field stays pure
# ambience/foley/music intent.
_AUDIO_META_COMMENTARY_RE = re.compile(
    r"\b(?:no\s+dialogue(?:\s+turns)?|no\s+speech|no\s+spoken\s+dialogue|"
    r"silent\s+behavior|clean\s+silent\s+tail(?:\s+at\s+the\s+end)?)\b\s*\.?",
    re.IGNORECASE,
)


def _sanitize_audio_meta_commentary(payload: dict[str, Any]) -> None:
    value = payload.get("audio")
    if isinstance(value, str) and _AUDIO_META_COMMENTARY_RE.search(value):
        cleaned = _AUDIO_META_COMMENTARY_RE.sub("", value)
        cleaned = re.sub(r"\s*[.:;,-]\s*(?=[.:;,-]|$)", " ", cleaned)
        payload["audio"] = re.sub(r"\s{2,}", " ", cleaned).strip(" .,:;-") or "ambient sound only"


def _project_silent_proposal(payload: dict[str, Any]) -> dict[str, str]:
    """Apply the explicit NO_DIALOGUE contract before quality validation.

    Real Qwen may select ``NO_DIALOGUE`` while still echoing speech in its
    advisory audio/actions/continuity prose.  That prose is not story or
    voice authority: the empty dialogue turn set is the backend mode signal.
    Project the unsafe parts here, before ``validate_clip_quality`` and before
    the H3 compiler, while preserving the original model response in the
    planning attempt evidence.  Active vocal events remain excluded by the
    caller so an intentionally authored nonverbal event is never erased.
    """

    from h3_studio.planning.h3_execution_prompt import project_silent_direction
    from h3_studio.production.speech_contract import project_silent_audio

    changed: dict[str, str] = {}
    original_audio = str(payload.get("audio") or "")
    payload["audio"] = project_silent_audio(original_audio)
    if payload["audio"] != original_audio:
        changed["audio"] = "PROJECTED_NONVOCAL_AUDIO"
    for field in (
        "purpose",
        "story_intent",
        "style",
        "continuity",
        "camera",
        "actions",
        "ending_state",
    ):
        original = str(payload.get(field) or "")
        projected, was_changed = project_silent_direction(original)
        payload[field] = projected
        if was_changed:
            changed[field] = "PROJECTED_SILENT_DIRECTION"
    return changed


_SPEECH_ACTION_REPLACEMENTS = (
    (re.compile(r"\blaunches into a [^,.]*story\b", re.IGNORECASE), "eagerly gestures with his notebook"),
    (re.compile(r"\bspeaks with genuine excitement\b", re.IGNORECASE), "gestures with genuine excitement"),
    (re.compile(r"\bspeaks excited(?:ly)?\b", re.IGNORECASE), "gestures excitedly"),
    (re.compile(r"\bspeaks clearly and quickly\b", re.IGNORECASE), "listens attentively"),
    (re.compile(r"\bcontinues walking and talking\b", re.IGNORECASE), "continues walking with lips closed"),
    (re.compile(r"\bwalking and talking\b", re.IGNORECASE), "walking with lips closed"),
    (re.compile(r"\bcontinues speaking\b", re.IGNORECASE), "continues walking silently"),
    (re.compile(r"\bkeeps talking\b", re.IGNORECASE), "walks silently"),
    (re.compile(r"\bkeeps telling the story\b", re.IGNORECASE), "listens silently"),
    (re.compile(r"\bis currently speaking\s*\(mouth open\)", re.IGNORECASE), "is listening (mouth closed)"),
    (re.compile(r"\(mouth open\)", re.IGNORECASE), "(mouth closed)"),
    (re.compile(r"\bmouth open\b", re.IGNORECASE), "mouth closed"),
)


def _enforce_speaker_action_consistency(
    payload: dict[str, Any],
    silent_character_labels: Iterable[str],
) -> None:
    """LF2-R4T-F16: PLANNER_SPEAKER_ACTION_CONSISTENCY.

    When characters are present but have NO authorized dialogue in the current
    target (SILENT_LISTENER / SILENT_ACTOR), they must never receive positive
    speech/speaking/talking prose in the model-facing execution prompt.
    Transform conflicting speech actions into valid silent listening/acting.
    """
    labels = tuple(label.strip() for label in silent_character_labels if label.strip())
    if not labels:
        return

    def sanitize_text(text: str) -> str:
        res = text
        for pattern, replacement in _SPEECH_ACTION_REPLACEMENTS:
            res = pattern.sub(replacement, res)
        for label in labels:
            # e.g. "Luca speaks", "Luca talks", "Luca is speaking"
            res = re.sub(
                rf"\b({re.escape(label)})\s+(speaks|talks|is speaking|is talking|begins speaking)\b",
                r"\1 listens silently",
                res,
                flags=re.IGNORECASE,
            )
        return res

    for field in ("actions", "purpose", "story_intent", "continuity", "ending_state"):
        val = payload.get(field)
        if isinstance(val, str) and val:
            payload[field] = sanitize_text(val)
        elif isinstance(val, Mapping):
            # ending_state dictionary
            serialized = json.dumps(val)
            cleaned = sanitize_text(serialized)
            with contextlib.suppress(Exception):
                payload[field] = json.loads(cleaned)


def _project_silent_director(director: Any) -> tuple[Any, dict[str, str]]:
    """Project untrusted Director prose without dropping the whole plan.

    A model can correctly select ``NO_DIALOGUE`` while echoing a speaking
    clause inside a structured blocking or SceneDirectorPlan field. The H3
    compiler must retain valid camera/blocking authority while removing that
    untrusted clause at the proposal boundary.
    """

    from h3_studio.planning.h3_execution_prompt import project_silent_direction
    from h3_studio.production.director import (
        SceneDirectorPlan,
        ShotIntent,
        SpatialBlockingIntent,
    )

    changed: dict[str, str] = {}

    def project(value: str, field: str) -> str:
        projected, was_changed = project_silent_direction(value)
        if was_changed:
            changed[field] = "PROJECTED_SILENT_DIRECTION"
        return projected

    scene = director.scene_director_plan
    scene_updates: dict[str, Any] = {}
    for field in (
        "visual_objective", "coverage_strategy", "shot_rhythm", "camera_style",
        "reaction_coverage", "spatial_continuity_guidance",
        "environment_lighting_continuity", "transition_language", "axis_guidance",
    ):
        value = str(getattr(scene, field) or "")
        if value:
            scene_updates[field] = project(value, f"scene_director_plan.{field}")
    projected_scene = scene.model_copy(update=scene_updates)

    shot = director.shot_intent
    shot_updates: dict[str, Any] = {}
    for field in (
        "start_framing", "end_framing", "movement_direction", "movement_target",
        "reaction_or_coverage_purpose", "continuity_notes",
    ):
        value = str(getattr(shot, field) or "")
        if value:
            shot_updates[field] = project(value, f"shot_intent.{field}")
    projected_shot = shot.model_copy(update=shot_updates)

    projected_blocking: list[Any] = []
    for index, item in enumerate(director.spatial_blocking):
        updates: dict[str, Any] = {}
        for field in (
            "facing_target", "gaze_target", "posture", "motion_action",
            "interaction_target", "entry_exit_state",
        ):
            value = str(getattr(item, field) or "")
            if value:
                updates[field] = project(value, f"spatial_blocking[{index}].{field}")
        if item.held_props:
            updates["held_props"] = tuple(
                project(value, f"spatial_blocking[{index}].held_props")
                for value in item.held_props
            )
        projected_blocking.append(item.model_copy(update=updates))

    projected = director.model_copy(
        update={
            "scene_director_plan": projected_scene,
            "shot_intent": projected_shot,
            "spatial_blocking": tuple(projected_blocking),
        }
    )
    if not isinstance(projected_scene, SceneDirectorPlan) or not isinstance(projected_shot, ShotIntent):
        raise TypeError("DIRECTOR_PROJECTION_TYPE_ERROR")
    if any(not isinstance(item, SpatialBlockingIntent) for item in projected_blocking):
        raise TypeError("BLOCKING_PROJECTION_TYPE_ERROR")
    return projected, changed


# LF2-R4T-F14-B2 root cause (docs/LF2-R4T-F14-B2-ACCEPTANCE-REPORT.md sec.
# 5-6): LLMClipProposal.planned_ending_state.character_states is an
# unconstrained dict[str, Any] key space, AND even the "safe" backend-
# derived fallback (ending_state.py::build_planned_ending_state) used to key
# it by SpeakerBinding.speaker_key -- the Speaker.key voice/reference-
# ROUTING identity ("s1"/"s2" in real production), not the real Entity/
# Character identity ("luca"/"alberto") the Creative Bible and canonical
# StoryLedger need. Both are resolved to canonical_character_identity()
# below via production/speaker_binding.py's shared, backend-authoritative
# resolver -- never by screen position, left/right order, or Clip ordering.
def _normalize_local_character_state_keys(
    character_states: Mapping[str, Any],
    bindings: Iterable[SpeakerBinding],
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Resolve an LLM-proposed ``planned_ending_state.character_states`` dict
    to canonical Character/Entity identity before it can ever reach
    canonical StoryLedger persistence.

    A key already equal to a real ``speaker_key``/``entity_key``/
    ``character_label`` (case-insensitive) resolves to that binding's
    ``canonical_character_identity`` -- never left as the routing-only
    ``speaker_key`` when a real Entity identity is available. A key
    matching a local subject-label pattern ("s1"/"S1"/"subject_2"/"(s3)")
    resolves the same way via ``subject_index``, which is backend-assigned
    from locked reference authority, never from render position/order. A
    key that matches neither is dropped from the resolved dict (never
    silently kept as a fake Character identity) and returned separately as
    unresolved evidence. An already-resolved entry always wins over one
    resolved later for the same canonical identity (``setdefault``), so a
    partially correct proposal is never downgraded.
    """
    by_raw, by_index = build_identity_resolution_map(bindings)
    resolved: dict[str, Any] = {}
    unresolved: list[str] = []
    for key, value in character_states.items():
        text_key = str(key)
        canonical = resolve_character_identity(text_key, by_raw, by_index)
        if canonical is not None:
            resolved.setdefault(canonical, value)
            continue
        unresolved.append(text_key)
    return resolved, tuple(unresolved)


def _hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _authority_bindings(packet: StoryPacket, proposal: LLMClipProposal) -> tuple[SpeakerBinding, ...]:
    """Resolve stable bindings from packet authority, never from LLM slots."""
    raw = packet.production_constraints.get("speaker_bindings")
    values: list[Mapping[str, Any]] = [item for item in raw if isinstance(item, Mapping)] if isinstance(raw, list) else []
    if not values:
        keys = list(packet.valid_speakers)
        if not keys:
            keys = list(dict.fromkeys(turn.speaker_key for turn in proposal.dialogue_turns))
        values = [
            {
                "speaker_key": key,
                "subject_index": index,
                "character_label": key,
                # Slot indexes are deliberately left unresolved until the
                # locked ReferencePreset is materialized at render
                # preparation. The planner may not invent them.
                "picture_slot_indexes": (),
                "audio_slot_index": index,
            }
            for index, key in enumerate(keys, 1)
        ]
    binding_fields = {
        "speaker_key",
        "subject_index",
        "character_label",
        "subject_id",
        "subject_key",
        "entity_id",
        "entity_key",
        "speaker_id",
        "picture_slot_indexes",
        "audio_slot_index",
    }
    return tuple(
        SpeakerBinding.model_validate(
            {key: value for key, value in item.items() if key in binding_fields}
        )
        for item in values
    )


_LLM_PROPOSAL_FIELDS = (
    "purpose", "story_intent", "style", "continuity", "camera", "actions",
    "audio", "music_intent", "ending_state", "planned_ending_state", "clip_mode",
    "silent_tail_seconds", "silent_head_seconds", "intentional_vocal_events",
    "emotional_goal", "relationship_change", "information_change", "subtext",
    "proposed_memory_deltas", "scene_director_plan", "shot_intent", "spatial_blocking",
)


def compile_llm_proposal(
    proposal: LLMClipProposal,
    packet: StoryPacket,
    *,
    authority_bindings: Iterable[SpeakerBinding] | None = None,
) -> ExecutableClipSpec:
    """Create executable data while preserving the proposal as evidence."""
    bindings = tuple(authority_bindings or _authority_bindings(packet, proposal))
    if not bindings:
        raise ValueError("REFERENCE_AUTHORITY_UNRESOLVED: no backend speaker bindings")
    payload = proposal.model_dump(mode="json")
    _sanitize_soft_authority_wording(payload)
    _sanitize_audio_meta_commentary(payload)
    silent_projection: dict[str, str] = {}
    if proposal.dialogue_mode == "NO_DIALOGUE" and not proposal.intentional_vocal_events:
        silent_projection = _project_silent_proposal(payload)
    provenance: dict[str, str] = {field: "LLM_PROPOSAL" for field in _LLM_PROPOSAL_FIELDS}
    provenance["dialogue_turns"] = "LLM_PROPOSAL"
    records = tuple((packet.current_beat or {}).get("required_event_records") or ()) or normalize_beat_events(
        (packet.current_beat or {}).get("required_events", ())
    )
    if records:
        # LF2-R4T-F13: scheduled_event_ids/progression_mode are backend
        # BeatExecutionSchedule authority, not an LLM decision. When the
        # current ordinal legally allows at most one event (the common
        # case: exactly one, or none for a BRIDGE unit), the compiler fills
        # it in directly -- the LLM is never asked to "remember" it, so it
        # cannot forget it (this is what structurally eliminates
        # STORY_ALIGNMENT_NO_PROGRESS for single-choice slots). Only when
        # the schedule leaves a genuine choice among more than one event
        # does the LLM's proposed_realized_event_ids (schema-constrained to
        # exactly that allowed set -- see schema_builder.py) become
        # authoritative.
        plan = packet.beat_execution_plan or {}
        schedule_known = bool(plan)
        allowed_ids = tuple(str(item) for item in (plan.get("allowed_event_ids_this_clip") or ()))
        progression_mode = str(plan.get("current_progression_mode") or "ADVANCE")
        by_id = {str(item["event_id"]): item for item in records}
        by_title = {str(item["title"]).casefold().strip(): str(item["event_id"]) for item in records}
        if not schedule_known:
            # No BeatExecutionSchedule was computed for this call (older/
            # lighter-weight callers, e.g. direct unit tests) -- fall back to
            # trusting the LLM-declared event IDs exactly as before F13,
            # rather than assuming zero allowed events.
            event_ids = tuple(proposal.beat_event_ids)
            if not event_ids and proposal.beat_events_advanced:
                event_ids = tuple(
                    by_title.get(str(item).casefold().strip(), str(item))
                    for item in proposal.beat_events_advanced
                )
            unknown = [item for item in event_ids if item not in by_id]
            if unknown:
                raise ValueError("BEAT_EVENT_ID_UNRESOLVED: " + ", ".join(unknown))
            scheduled_event_ids = event_ids
            provenance["scheduled_event_ids"] = "LLM_PROPOSAL" if event_ids else "PACING_AUTHORITY"
        elif len(allowed_ids) <= 1:
            scheduled_event_ids = allowed_ids
            provenance["scheduled_event_ids"] = "PACING_AUTHORITY"
        else:
            chosen = tuple(proposal.proposed_realized_event_ids) or tuple(proposal.beat_event_ids)
            if not chosen and proposal.beat_events_advanced:
                chosen = tuple(
                    by_title.get(str(item).casefold().strip(), str(item))
                    for item in proposal.beat_events_advanced
                )
            unknown = [item for item in chosen if item not in by_id]
            if unknown:
                raise ValueError("BEAT_EVENT_ID_UNRESOLVED: " + ", ".join(unknown))
            outside_schedule = [item for item in chosen if item not in allowed_ids]
            if outside_schedule:
                raise ValueError(
                    "LLM_EVENT_OUTSIDE_CURRENT_SCHEDULE: " + ", ".join(outside_schedule)
                )
            if not chosen:
                raise ValueError(
                    "MISSING_OR_INVALID_EVENT_REALIZATION: scheduled unit allows a choice "
                    "among " + ", ".join(allowed_ids) + " but the proposal selected none"
                )
            scheduled_event_ids = chosen
            provenance["scheduled_event_ids"] = "LLM_PROPOSAL"
        payload["scheduled_event_ids"] = scheduled_event_ids
        payload["beat_event_ids"] = scheduled_event_ids
        payload["beat_events_advanced"] = tuple(
            str(by_id[item]["title"]) for item in scheduled_event_ids if item in by_id
        )
        payload["progression_mode"] = progression_mode
        provenance["beat_event_ids"] = provenance["scheduled_event_ids"]
        provenance["beat_events_advanced"] = provenance["scheduled_event_ids"]
        provenance["progression_mode"] = "PACING_AUTHORITY"
    authored = [
        item
        for item in packet.authored_dialogue_lines
        if isinstance(item, Mapping) and item.get("text")
    ]
    # An authored dialogue table is an exact-text authority, not an
    # instruction to make every Clip in a Beat spoken.  Only a proposal that
    # actually contains dialogue can select authored lines.
    selected_authored: list[Mapping[str, Any]] = []
    if proposal.dialogue_turns and authored:
        requested_ids = {
            str(turn.line_id)
            for turn in proposal.dialogue_turns
            if turn.line_id
        }
        if requested_ids:
            selected_authored = [
                item
                for item in authored
                if str(item.get("line_id") or item.get("line_key") or item.get("id"))
                in requested_ids
            ]
        else:
            # Legacy/frozen providers may not emit line IDs. Preserve order
            # and speaker identity while still taking the text from the
            # authored source.
            selected_authored = [
                item
                for item, turn in zip(authored, proposal.dialogue_turns, strict=False)
                if str(item.get("speaker_key")) == turn.speaker_key
            ]
    if proposal.dialogue_turns and authored and not selected_authored:
        raise ValueError("DIALOGUE_LINE_AUTHORITY_UNRESOLVED")
    if selected_authored:
        # Authored lines are exact text authority. The model can still select
        # the dramatic moment and delivery, but cannot rewrite the line.
        proposal_by_line_id = {
            str(turn.line_id): turn
            for turn in proposal.dialogue_turns
            if turn.line_id
        }
        proposal_by_order = {
            index: turn for index, turn in enumerate(proposal.dialogue_turns, 1)
        }

        def proposal_turn_for_item(index: int, item: Mapping[str, Any]) -> Any | None:
            return proposal_by_line_id.get(str(item.get("line_id"))) or proposal_by_order.get(index)

        def build_authored_turn(index: int, item: Mapping[str, Any]) -> DialogueTurn:
            selected = proposal_turn_for_item(index, item)
            return DialogueTurn(
                order=index,
                speaker_key=str(item["speaker_key"]),
                text=str(item["text"]),
                language=str(item.get("language") or (selected.language if selected else "English")),
                delivery=tuple(str(value) for value in (item.get("delivery") or (selected.delivery if selected else ()))),
                speech_rate=item.get("speech_rate") or (selected.speech_rate if selected else None),
                delivery_intent=item.get("delivery_intent") or (selected.delivery_intent if selected else None),
                subtext=selected.subtext if selected else None,
                performance_intent=selected.performance_intent if selected else "",
                listener_behavior=selected.listener_behavior if selected else "",
                relationship_delta_target=selected.relationship_delta_target if selected else "",
                body_action=selected.body_action if selected else "",
                line_id=str(item["line_id"]) if item.get("line_id") else None,
                utterance_state=selected.utterance_state if selected else "COMPLETE",
                interrupts_turn_order=selected.interrupts_turn_order if selected else None,
                boundary_hint=selected.boundary_hint if selected else None,
            )

        turns = tuple(
            build_authored_turn(index, item)
            for index, item in enumerate(selected_authored, 1)
        )
        payload["dialogue_turns"] = turns
        provenance["dialogue_turns"] = "STORY_AUTHORITY"

    known_speaker_keys = {item.speaker_key for item in bindings}
    proposed_present = set(proposal.present_subject_keys)
    unknown_present = proposed_present - known_speaker_keys
    if unknown_present:
        raise ValueError(
            "PRESENT_SUBJECT_KEYS_UNRESOLVED: references unbound speaker(s): "
            + ", ".join(sorted(unknown_present))
        )
    resolved_turns = payload.get("dialogue_turns") or ()
    active_speakers = {
        (turn.speaker_key if hasattr(turn, "speaker_key") else turn["speaker_key"])
        for turn in resolved_turns
    }
    if proposal.present_subject_keys:
        present_subject_keys: tuple[str, ...] = tuple(proposal.present_subject_keys)
        provenance["present_subject_keys"] = "LLM_PROPOSAL"
    elif active_speakers and active_speakers.issubset(known_speaker_keys):
        # Deterministic inference: only when unambiguous (every active
        # speaker is a known binding). Never default to the full Scene
        # roster here -- an entirely silent/no-signal proposal falls through
        # to () below, where ClipSpec.validate_present_subject_keys applies
        # the proven-safe full-roster default instead of a guess.
        present_subject_keys = tuple(sorted(active_speakers))
        provenance["present_subject_keys"] = "BACKEND_COMPILER"
    else:
        present_subject_keys = ()
        provenance["present_subject_keys"] = "BACKEND_COMPILER"
    payload["present_subject_keys"] = present_subject_keys

    effective_present = set(present_subject_keys) or {b.speaker_key for b in bindings}
    silent_keys = effective_present - active_speakers
    silent_labels = [b.character_label for b in bindings if b.speaker_key in silent_keys]
    if silent_labels:
        _enforce_speaker_action_consistency(payload, silent_labels)

    from h3_studio.production.director import (
        SceneDirectorPlan,
        default_director_plan,
        validate_blocking_subjects,
    )


    director = default_director_plan(
        visual_objective=proposal.purpose,
        continuity=proposal.continuity,
        camera=proposal.camera,
    )
    update_dict: dict[str, Any] = {}
    if proposal.shot_intent is not None:
        update_dict["shot_intent"] = proposal.shot_intent
    if proposal.scene_director_plan is not None:
        update_dict["scene_director_plan"] = proposal.scene_director_plan
    if proposal.spatial_blocking:
        update_dict["spatial_blocking"] = proposal.spatial_blocking
    if update_dict:
        director = director.model_copy(update=update_dict)
    if proposal.dialogue_mode == "NO_DIALOGUE" and not proposal.intentional_vocal_events:
        director, director_projection = _project_silent_director(director)
        silent_projection.update(director_projection)
    elif silent_labels and director.scene_director_plan is not None:
        # Sanitize any accidental speaking prose from director plan
        current_scene_plan = director.scene_director_plan
        plan_dict = current_scene_plan.model_dump()
        for k, v in plan_dict.items():
            if isinstance(v, str):
                for pat, rep in _SPEECH_ACTION_REPLACEMENTS:
                    v = pat.sub(rep, v)
                for lbl in silent_labels:
                    v = re.sub(
                        rf"\b({re.escape(lbl)})\s+(speaks|talks|is speaking|is talking|begins speaking)\b",
                        r"\1 listens silently",
                        v,
                        flags=re.IGNORECASE,
                    )
                plan_dict[k] = v
        director = director.model_copy(update={"scene_director_plan": SceneDirectorPlan.model_validate(plan_dict)})
    blocking_errors = validate_blocking_subjects(
        director.spatial_blocking,
        known_subject_indexes=(binding.subject_index for binding in bindings),
    )
    if blocking_errors:
        raise ValueError("; ".join(blocking_errors))
    payload.update(
        {
            "scene_director_plan": director.scene_director_plan,
            "shot_intent": director.shot_intent,
            "spatial_blocking": director.spatial_blocking,
        }
    )

    # LF2-R4T-F14-B2: normalize planned_ending_state.character_states keys to
    # backend speaker_key identity BEFORE this ExecutableClipSpec can ever be
    # read as canonical evidence (review_command_service.py's "MATCHES_PLANNED"
    # approval fast path writes build_planned_ending_state()'s return value --
    # which is this proposal's own planned_ending_state when the LLM supplied
    # one -- straight into actual_ending_state with no other normalization
    # step). See _normalize_local_character_state_keys for the exact rule.
    raw_planned_ending = payload.get("planned_ending_state")
    if isinstance(raw_planned_ending, Mapping):
        raw_character_states = raw_planned_ending.get("character_states")
        if isinstance(raw_character_states, Mapping) and raw_character_states:
            resolved_states, unresolved_labels = _normalize_local_character_state_keys(
                raw_character_states, bindings
            )
            normalized_ending = dict(raw_planned_ending)
            normalized_ending["character_states"] = resolved_states
            if unresolved_labels:
                # Forensic-only: never treated as Character identity or read
                # by story_state_ledger.py (which only reads recognized keys
                # off each entry keyed by a real entity_key). Kept visible
                # for audit rather than silently discarded.
                normalized_ending["_unresolved_local_character_labels"] = unresolved_labels
            payload["planned_ending_state"] = normalized_ending
            provenance["planned_ending_state"] = (
                "LLM_PROPOSAL" if not unresolved_labels and resolved_states == dict(raw_character_states)
                else "LLM_PROPOSAL_NORMALIZED"
            )

    payload.update(
        {
            "bindings": bindings,
            "first_speaker": (
                turns[0].speaker_key
                if selected_authored
                else proposal.dialogue_turns[0].speaker_key
                if proposal.dialogue_turns
                else None
            ),
            "last_speaker": (
                turns[-1].speaker_key
                if selected_authored
                else proposal.dialogue_turns[-1].speaker_key
                if proposal.dialogue_turns
                else None
            ),
            "schema_version": "r4t-f7-executable-v1",
            "speech_contract": None,
            "auxiliary_audio_slots": (),
            "allowed_video_audio_slots": (),
            "proposal_sha256": _hash(proposal.model_dump(mode="json")),
            "compiled_authority_hash": _hash(
                {
                    "story_authority": packet.story_authority,
                    "scope": packet.clip_planning_envelope,
                    "beat_execution_plan": packet.beat_execution_plan,
                    "production_constraints": packet.production_constraints,
                    "current_temporal_authority": packet.current_temporal_authority,
                    "bindings": [item.model_dump(mode="json") for item in bindings],
                    "workflow_role": packet.workflow_role,
                }
            ),
        }
    )
    provenance["bindings"] = "REFERENCE_AUTHORITY"
    for field in ("first_speaker", "last_speaker", "schema_version", "speech_contract",
                  "auxiliary_audio_slots", "allowed_video_audio_slots",
                  "proposal_sha256", "compiled_authority_hash"):
        provenance[field] = "BACKEND_COMPILER"
    # proposed_realized_event_ids is an LLMClipProposal-only selector field --
    # its resolved value is folded into scheduled_event_ids above; ClipSpec
    # (extra="forbid") has no such field, so it must not survive into the
    # compiled payload.
    payload.pop("proposed_realized_event_ids", None)
    # LF2-R4T-F14-D2: dialogue_arc_proposal is creative planning-time data,
    # never an execution field -- ClipSpec/ExecutableClipSpec (extra="forbid")
    # have no such field either. Preserve it as evidence via the same
    # object.__setattr__ side-channel PlanningService already uses for
    # _dialogue_split_plan, rather than losing it at compile time.
    dialogue_arc_proposal = payload.pop("dialogue_arc_proposal", None)
    # LF2-R4T-F14-Q2: dialogue_mode is planning-time mode-selection data, not
    # an execution field -- ClipSpec/ExecutableClipSpec (extra="forbid") have
    # no such field. Preserve it (and whether it was model-declared vs
    # legacy-inferred) as evidence via the same object.__setattr__
    # side-channel used for _dialogue_arc_proposal, so PlanningService can
    # report RAW_MODEL_DIALOGUE_MODE / DIALOGUE_MODE_SOURCE without ever
    # treating this as execution authority.
    dialogue_mode = payload.pop("dialogue_mode", None)
    payload["field_provenance"] = provenance
    spec = ExecutableClipSpec.model_validate(payload)
    from h3_studio.production.speech_contract import SpeechContract

    spec = spec.model_copy(update={"speech_contract": SpeechContract.from_clip_spec(spec)})
    if silent_projection:
        object.__setattr__(spec, "_silent_proposal_projection", silent_projection)
    if dialogue_arc_proposal:
        object.__setattr__(spec, "_dialogue_arc_proposal", dialogue_arc_proposal)
    object.__setattr__(spec, "_dialogue_mode", dialogue_mode)
    object.__setattr__(spec, "_dialogue_mode_source", proposal.dialogue_mode_source)
    object.__setattr__(
        spec, "_dialogue_arc_proposal_dropped", proposal.dialogue_arc_proposal_dropped
    )
    # LF2-R4T-F15-G: final executable-boundary SpeechRequirement assertion.
    # No caller may bypass this -- the LLM never sets story authority, only
    # the backend-resolved packet.speech_requirement does.
    assert_speech_requirement_satisfied(
        is_silent=spec.is_silent, requirement=_packet_speech_requirement(packet)
    )
    return spec


def parse_and_compile_clip_proposal(
    payload: Mapping[str, Any],
    packet: StoryPacket,
) -> ExecutableClipSpec:
    """Parse new proposal data and retain compatibility with old snapshots."""
    if "bindings" in payload:
        legacy = ClipSpec.model_validate(payload)
        spec = ExecutableClipSpec.model_validate(
            {
                **legacy.model_dump(mode="json"),
                "proposal_sha256": _hash(payload),
                "compiled_authority_hash": _hash(packet.clip_planning_envelope),
                "compiler_version": "r4t-f7-legacy-adapter",
            }
        )
        # LF2-R4T-F15-G: the legacy adapter bypasses compile_llm_proposal
        # entirely, so it needs its own final-boundary assertion.
        assert_speech_requirement_satisfied(
            is_silent=spec.is_silent, requirement=_packet_speech_requirement(packet)
        )
        return spec
    return compile_llm_proposal(LLMClipProposal.model_validate(payload), packet)
