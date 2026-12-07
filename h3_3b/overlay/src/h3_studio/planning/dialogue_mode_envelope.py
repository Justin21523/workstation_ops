"""LF2-R4T-F14-Q2P -- compact, backend-derived input for Stage A mode selection.

``DialogueModeEnvelope`` is built by projecting a *subset* of the SAME
real, already Q1-relevance-filtered payload ``build_planner_input_payload``
already assembles for the full single-stage planner call (see
``story/packet.py``) -- it never reimplements relevance filtering, never
hand-builds synthetic memory, and never reads any in-flight/unapproved
DialogueArc continuation state (StoryPacket carries no such field at all;
only approved evidence -- ``canonical_reality``, ``creative_authority``'s
``canonical_current_state`` -- ever reaches this envelope). This is a
compact CLASSIFICATION input, not a second copy of the full ~3-4k token
Planner prompt.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.planning.schemas import DialogueMode, StoryPacket
from h3_studio.story.packet import build_planner_input_payload
from h3_studio.story.speech_authority import SpeechRequirement


class DialogueModeEnvelope(BaseModel):
    """Read-only classification input. Contains no benchmark labels, no
    fixture category, no expected mode -- only real backend authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    beat_goal: str
    beat_conflict: str
    beat_required_change: str
    dramatic_unit: str
    exit_intent: str
    allowed_event_titles: tuple[str, ...] = Field(default=(), max_length=8)
    valid_speaker_count: int = Field(ge=0)
    authoritative_dialogue_obligation: bool
    speech_requirement: SpeechRequirement
    speech_requirement_source: str
    authored_dialogue_line_count: int = Field(ge=0)
    authored_dialogue_distinct_speaker_count: int = Field(ge=0)
    relevant_unresolved_threads: tuple[str, ...] = Field(default=(), max_length=6)
    relevant_open_callbacks: tuple[str, ...] = Field(default=(), max_length=6)
    relevant_character_knowledge: tuple[str, ...] = Field(default=(), max_length=8)
    available_speech_sec: float | None = None
    recommended_total_words: int | None = None
    allowed_modes: tuple[DialogueMode, ...] = Field(min_length=1, max_length=3)


def _allowed_modes(
    *,
    valid_speaker_count: int,
    authoritative_dialogue_obligation: bool,
    speech_requirement: SpeechRequirement,
) -> tuple[DialogueMode, ...]:
    """LF2-R4T-F14-Q2P sec.2/7: narrow ``allowed_modes`` ONLY when backend
    authority makes a speaking mode literally impossible -- no valid
    backend-authorized speaker AND no authoritative exact dialogue
    obligation. ``bridge_allowed``, empty ``authored_dialogue_lines`` alone,
    participant count, or ``dramatic_unit`` value must NEVER narrow this set
    (they are weak proxies, not authority) -- see the module docstring and
    the Q2P acceptance report for the explicit rejection of that shortcut.
    """
    if speech_requirement is SpeechRequirement.FORBIDDEN:
        return ("NO_DIALOGUE",)
    if speech_requirement is SpeechRequirement.REQUIRED:
        return ("ORDINARY_DIALOGUE", "MULTI_TURN_ARC")
    if valid_speaker_count == 0 and not authoritative_dialogue_obligation:
        return ("NO_DIALOGUE",)
    return ("NO_DIALOGUE", "ORDINARY_DIALOGUE", "MULTI_TURN_ARC")


def build_dialogue_mode_envelope(
    packet: StoryPacket, creative_direction: str = ""
) -> DialogueModeEnvelope:
    payload: dict[str, Any] = build_planner_input_payload(packet, creative_direction=creative_direction)
    beat_execution = payload["beat_execution"]
    production_authority = payload["production_authority"]
    creative_authority = payload["creative_authority"]
    canonical_reality = payload["canonical_reality"]
    durable_memory = canonical_reality.get("durable_memory") or {}
    speech_envelope = production_authority.get("speech_production_envelope") or {}
    raw_speech_requirement = production_authority.get("speech_requirement") or {}
    speech_authority = SpeechRequirement(str(raw_speech_requirement.get("speech_requirement") or "OPTIONAL"))
    speech_authority_source = str(raw_speech_requirement.get("source") or "LEGACY_UNSPECIFIED")

    authored_lines = production_authority.get("authored_dialogue_lines") or []
    authored_speakers = {
        str(item.get("speaker_key")) for item in authored_lines if isinstance(item, dict) and item.get("speaker_key")
    }
    valid_speaker_count = len(production_authority.get("valid_speakers") or ())
    authoritative_obligation = bool(authored_lines)

    threads = tuple(
        str(item.get("summary"))
        for item in (durable_memory.get("unresolved_threads") or [])
        if isinstance(item, dict) and item.get("summary")
    )[:6]
    callbacks = tuple(
        str(item.get("setup_summary"))
        for item in (durable_memory.get("open_callbacks") or [])
        if isinstance(item, dict) and item.get("setup_summary")
    )[:6]

    knowledge: list[str] = []
    characters = (
        creative_authority.get("characters_relationships_world", {}).get("characters") or {}
    )
    if isinstance(characters, dict):
        for name, item in characters.items():
            if not isinstance(item, dict):
                continue
            canonical_current = item.get("canonical_current_state") or {}
            for entry in canonical_current.get("knowledge") or []:
                if not isinstance(entry, dict):
                    continue
                status = entry.get("epistemic_status")
                summary = entry.get("fact_summary")
                if status and summary:
                    knowledge.append(f"{name}: {status} -- {summary}")
    knowledge = knowledge[:8]

    allowed_events = beat_execution.get("allowed_events_this_clip") or []
    allowed_event_titles = tuple(
        str(item.get("title") if isinstance(item, dict) else item) for item in allowed_events
    )[:8]

    available_speech_sec = speech_envelope.get("available_speech_sec")
    recommended_total_words = speech_envelope.get("recommended_total_words")

    return DialogueModeEnvelope(
        beat_goal=str(packet.goal),
        beat_conflict=str(packet.conflict),
        beat_required_change=str(packet.required_change),
        dramatic_unit=str(beat_execution.get("dramatic_unit") or ""),
        exit_intent=str(beat_execution.get("exit_intent") or ""),
        allowed_event_titles=allowed_event_titles,
        valid_speaker_count=valid_speaker_count,
        authoritative_dialogue_obligation=authoritative_obligation,
        speech_requirement=speech_authority,
        speech_requirement_source=speech_authority_source,
        authored_dialogue_line_count=len(authored_lines),
        authored_dialogue_distinct_speaker_count=len(authored_speakers),
        relevant_unresolved_threads=threads,
        relevant_open_callbacks=callbacks,
        relevant_character_knowledge=tuple(knowledge),
        available_speech_sec=(
            float(available_speech_sec) if isinstance(available_speech_sec, (int, float)) else None
        ),
        recommended_total_words=(
            int(recommended_total_words) if isinstance(recommended_total_words, (int, float)) else None
        ),
        allowed_modes=_allowed_modes(
            valid_speaker_count=valid_speaker_count,
            authoritative_dialogue_obligation=authoritative_obligation,
            speech_requirement=speech_authority,
        ),
    )
