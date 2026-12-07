"""Deterministic MiniMax H3 model-facing prompt projection.

PromptMaster remains the internal semantic/debug document.  H3 receives this
smaller projection so that inactive voice authority and duplicated dialogue do
not accidentally become audio conditioning.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.planning.dialogue_leak import NARRATED_SPEECH_RE
from h3_studio.planning.schemas import (
    CharacterTargetParticipation,
    ClipSpec,
    ResolvedTargetParticipationPlan,
)
from h3_studio.planning.target_timeline import materialize_target_timeline
from h3_studio.production.director import (
    director_prose,
    director_prose_v2,
    shot_framing_authority_clause,
)
from h3_studio.production.speech_contract import validate_silent_text_audio
from h3_studio.production.speech_delivery import delivery_intent_prose, speech_rate_prose

# Pinned upstream MiniMax-AI/MiniMax-H3 revision this renderer is built
# against (see docs/H3_OFFICIAL_REF2VA_PROMPT_CONTRACT.md). Keep this
# constant in sync whenever that document's pinned commit is re-verified or
# bumped -- it is persisted per-Candidate as prompt-provenance evidence.
H3_OFFICIAL_SOURCE_REVISION = "35491cdba2adfe62a510f725e8619f8e58783ea2"
H3_RENDERER_VERSION = "h3-execution-v2"
H3_CONFORMANCE_VERSION = "h3-conformance-v1"
# H3 Production Studio qualification (2026-09): the empirically-golden
# execution style demonstrated by Q1 (real six-section render, human
# approved) -- clean, minimal, closed-world per-section content on top of
# the UNCHANGED official six-section MiniMax H3 Ref2VA envelope. This is a
# serializer-content profile, not a different prompt grammar: the six
# section labels (subject_definitions/summary/retention_analysis/
# detailed_description/overall_soundscape/non_diegetic_music) never change.
H3_OFFICIAL_CLEAN_REF2VA_V1 = "h3-official-clean-ref2va-v1"
# H3 MODEL-FACING PROMPT ARCHITECTURE HARDENING (2026-09): a new,
# ADDITIVE serializer-content profile. V1 above is fully preserved,
# byte-identical, for historical/replay use (Q1-Q8's canonical evidence
# stays attributable to V1) -- V2 is a candidate REPLACEMENT profile that
# does not become the production default until it passes controlled real
# qualification. V2's real fixes vs V1 (each traced to a real R1/T2-A
# forensic finding, not cosmetic): (1) summary: becomes a real official
# task-prefixed summary instead of the generic
# "Execute the current visual and spoken moment." filler; (2) camera/
# continuity prose drops backend-labelled "Shot purpose: coverage."/
# "Director guidance: ..."/"Preserve the authorized transition..." leak
# while keeping every real film instruction (framing, movement, static/
# transition markers `validate_resolved_execution_intent` depends on);
# (3) the numeric "Execution timeline: 0.35s-3.95s: ..." dialogue-
# duration-range block is REMOVED for the SPEECH branch -- that range may
# itself invite H3 to fill the stated interval with vocalization past
# the authorized line; V2 instead serializes natural chronological prose
# (physical setup -> dialogue event -> positive physical closure), never
# a numeric speech window; (4) overall_soundscape: strips any
# dialogue-referencing leak ("under the dialogue" etc). The SILENT branch
# is untouched under V2 (already empirically clean per N1/N2 evidence).
H3_OFFICIAL_NATIVE_REF2VA_V2 = "h3-official-native-ref2va-v2"


class H3ExecutionPromptResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = "h3-execution-v2"
    prompt_profile: str = H3_OFFICIAL_CLEAN_REF2VA_V1
    text: str = Field(min_length=1)
    sha256: str = Field(min_length=64, max_length=64)
    mode: str
    sections: dict[str, str] = {}
    active_speakers: tuple[str, ...] = ()
    active_audio_slots: tuple[int, ...] = ()
    dialogue_occurrences: dict[str, int] = {}
    dialogue_sha256: str
    sampled_duration_sec: float | None = None
    trimmed_context_sec: float | None = None
    effective_new_footage_sec: float | None = None


class H3PromptCompilationError(ValueError):
    """Raised when a validated ClipSpec cannot be projected into a compliant
    H3 prompt.

    Distinct from a bare ``ValueError`` so callers (``candidate_adapter``,
    ``auto_prepare_next_candidate``) can classify this as a prompt-compile
    failure rather than mislabeling it as a database/persistence failure.
    """

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


# These patterns detect actual model-facing speech STRUCTURES (dialogue
# tags, audio-reference tags, speaker tokens, and the handoff/voice-identity
# prose those structures require). SILENT mode already structurally omits
# dialogue_lines/<d>/<Audio N>/(Sx) by construction (see the `mode ==
# "SILENT"` branch below, which never emits them) — this check is therefore
# a belt-and-suspenders invariant guard against a future code regression,
# not the primary correctness guarantee. It intentionally does NOT scan for
# ordinary prose words like "conversation"/"speaks"/"said" or quoted
# substrings in isolation: those are legitimate silent-scene description and
# produced false positives (SILENT_EXECUTION_PROMPT_SPEECH_LEAK) on valid
# ClipSpecs whose free-form actions/camera/audio text merely mentioned
# background chatter or a quoted sign, with no actual speech structure
# present.
#
# LF2-R4T-F12 live-run finding: a *combination* of a speech verb followed
# closely by a quoted line is a different, genuine leak class -- the LLM
# narrating exact dialogue as free-form prose ("Luca speaks... 'You're
# here!'") instead of using dialogue_turns. That text flows verbatim into
# the compiled SILENT prompt's ambience/description section and H3 has
# actually vocalized it in real live renders (confirmed via Whisper:
# transcript matched the narrated quote exactly, no_speech_prob=0.08). A
# bare quoted sign never pairs a speech verb with a quote, so this stays
# narrow enough to keep that exemption.
_SILENT_LEAK_PATTERNS = (
    re.compile(r"<\s*d\s*>", re.I),
    re.compile(r"<\s*audio\s+\d+\s*>", re.I),
    re.compile(r"\(S\d+(?:\s*,\s*S\d+)*\)", re.I),
    re.compile(r"\bspeaker\s+handoff\b", re.I),
    re.compile(r"\bvoice[- ]identity\b", re.I),
    re.compile(r"\bactive\s+speaker\b", re.I),
    # LF2-R4T-F13: shared with planning/dialogue_leak.py's proposal-level
    # (pre-compile) check -- one definition, not two.
    NARRATED_SPEECH_RE,
)

# A silent Clip must not carry positive human-speech direction in any
# free-form field projected into H3. Negative instructions such as "says
# nothing" remain allowed; positive speech direction fails closed.
_SILENT_POSITIVE_SPEECH_PATTERNS = (
    re.compile(
        r"\b(?:voice|speech|dialogue|conversation)\s+"
        r"(?:is|are|was|were|continues?|carries?|fills?|drifts?|reference|"
        r"instruction|direction|track|recording)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:speaks?|talks?|talking|speaking|said|says?|responds?|"
        r"replies?|answers?|whispers?|mutters?|interrupts?)\b",
        re.I,
    ),
)
_SILENT_NEGATION_RE = re.compile(
    r"\b(?:no|not|never|without|nothing|silent|silence|quiet|quietly|"
    r"does\s+not|do\s+not|did\s+not|doesn't|don't|didn't)\b",
    re.I,
)

# Planner prose is advisory when the explicit mode is NO_DIALOGUE.  A real
# Qwen response can still put an active speech clause in ``actions`` or
# ``continuity`` even though it correctly returned no dialogue turns.  Keep
# the physical part of that sentence, but remove the untrusted speech clause
# before it reaches the quality gate/compiler.  This is deliberately a small
# projection, not a language rewriter: if the remaining text is ambiguous we
# use a conservative silent direction rather than inventing story content.
_SILENT_ACTIVE_SPEECH_CLAUSE_RE = re.compile(
    r"(?:\s*(?:as|while|and|but)\s+)?"
    r"(?:[A-Z][A-Za-z0-9_'\u2019-]*|he|she|they|the\s+(?:character|subject))\s+"
    r"(?:continues?\s+)?(?:speaks?|talks?|talking|speaking|says?|responds?|"
    r"replies?|answers?|whispers?|mutters?|interrupts?)\b[^.!?;]*",
    re.IGNORECASE,
)
_SILENT_CURRENT_SPEECH_STATE_RE = re.compile(
    r"\b(?:mid[- ]sentence|mouths?\s+(?:is|are)\s+open|mouth\s+open|"
    r"articulating|vocalizing|voicing)\b[^.!?;]*",
    re.IGNORECASE,
)


def project_silent_direction(value: str) -> tuple[str, bool]:
    """Remove active speech from untrusted silent-scene direction.

    Returns ``(projected_text, changed)``.  The function is used at the
    proposal-to-execution boundary; direct prompt compilation still fails
    closed for an unprojected ``ClipSpec`` so callers cannot bypass the
    producer contract accidentally.
    """

    original = str(value or "").strip()
    projected = _SILENT_ACTIVE_SPEECH_CLAUSE_RE.sub("", original)
    projected = _SILENT_CURRENT_SPEECH_STATE_RE.sub("", projected)
    # If a sentence still contains positive voice/speech direction (for
    # example ``Luca's voice is clear``), discard only that sentence and keep
    # neighboring physical/environment detail.
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+|;\s*", projected)
        if sentence.strip()
    ]
    retained: list[str] = []
    for sentence in sentences:
        if _positive_silent_speech_match(sentence) is None:
            retained.append(sentence)
    projected = " ".join(retained)
    projected = re.sub(r"\s+([,.!?])", r"\1", projected)
    projected = re.sub(r"\s{2,}", " ", projected).strip(" ,;:-")
    changed = projected.casefold() != original.casefold()
    if not projected:
        projected = "Visible subjects remain silent with closed mouths."
        changed = True
    # The fallback and all normal branches must themselves satisfy the strict
    # compiler matcher.  This guard prevents a future regex edit from
    # reintroducing a positive phrase through the repair path.
    if _positive_silent_speech_match(projected) is not None:
        projected = "Visible subjects remain silent with closed mouths."
        changed = True
    return projected, changed


def _positive_silent_speech_match(text: str) -> re.Match[str] | None:
    """Find positive speech direction while allowing explicit silence rules."""

    for pattern in _SILENT_POSITIVE_SPEECH_PATTERNS:
        for match in pattern.finditer(text):
            prefix = text[max(0, match.start() - 32) : match.start()]
            suffix = text[match.end() : match.end() + 24]
            context = prefix + match.group(0) + suffix
            if re.search(
                r"\b(?:ready|about|poised|preparing)\s+to\s+speak\b",
                context,
                re.I,
            ):
                # A silent reaction may end with a subject prepared for a
                # future turn. That is not current audible speech.
                continue
            if re.search(
                r"\b(?:was|were|had|just|already|previously)\s+(?:just\s+)?said\b|"
                r"\bbefore\s+responding\b",
                context,
                re.I,
            ):
                # Retrospective story context is not an instruction to speak
                # during this silent reaction Clip.
                continue
            if _SILENT_NEGATION_RE.search(prefix) or re.match(
                r"\s+(?:nothing|no\s+words?|not|silent|silently)\b", suffix, re.I
            ):
                continue
            return match
    return None


def _project_silent_freeform_fields(spec: ClipSpec) -> dict[str, str]:
    """Project silent-facing prose without allowing speech direction through.

    Actions, objectives, ending state, style, and audio are authoritative
    enough that contradictory positive speech must fail closed. Camera and
    continuity prose are advisory; if a planner mentions speech there, use a
    neutral physical-continuity instruction instead of forwarding it.
    """

    projected: dict[str, str] = {}
    for field in (
        "purpose",
        "story_intent",
        "style",
        "continuity",
        "camera",
        "actions",
        "ending_state",
        "audio",
    ):
        value = str(getattr(spec, field, "") or "")
        match = _positive_silent_speech_match(value)
        if match is not None:
            if field in {"camera", "continuity"}:
                projected[field] = (
                    "Use a restrained camera motivated by visible action only."
                    if field == "camera"
                    else "Preserve physical positions, environment, and camera continuity only."
                )
                continue
            raise H3PromptCompilationError(
                "SILENT_EXECUTION_PROMPT_SPEECH_LEAK",
                f"SILENT_EXECUTION_PROMPT_SPEECH_LEAK: {field} contains "
                f"positive speech direction near {match.group(0)!r}",
            )
        projected[field] = value
    return projected


_SILENT_ENDING_DENIED_KEYS = frozenset(
    {
        "speech",
        "speech_state",
        "mouth",
        "mouth_state",
        "active_speaker",
        "active_speaker_at_boundary",
        "first_speaker",
        "last_speaker",
        "speaker_boundary",
        "voice",
        "audio",
    }
)


def project_silent_ending(value: Any, *, key: str = "") -> Any:
    """Keep physical/environment continuity, never prior speech state."""

    if key.casefold() in _SILENT_ENDING_DENIED_KEYS:
        return None
    if isinstance(value, Mapping):
        projected: dict[str, Any] = {}
        for child_key, child_value in value.items():
            child = project_silent_ending(child_value, key=str(child_key))
            if child not in (None, "", [], {}):
                projected[str(child_key)] = child
        return projected
    if isinstance(value, (list, tuple)):
        items = [project_silent_ending(item, key=key) for item in value]
        return [item for item in items if item not in (None, "", [], {})]
    if isinstance(value, str) and _positive_silent_speech_match(value):
        return None
    return value


_MODEL_FACING_DENIED_AUTHORITY_KEYS = frozenset(
    {
        "evidence",
        "source_candidate_id",
        "source_clip_id",
        "candidate_id",
        "rendered_video_sha256",
        "workflow_role",
        "confirmation_mode",
        "transition_authorized",
        "provenance",
        "ending_state_provenance",
        "story_state",
        "active_speaker_at_boundary",
        "speaker_boundary",
        # Backend routing/provenance flag -- never creative content. Kept in
        # sync with h3_prompt_semantic_coverage.py's own denied-key list,
        # which treats every OTHER environment_authority value (including
        # scene_continuity_mode) as required model-facing content.
        "source",
        "scene_id",
        "clip_id",
        "episode_id",
        "project_id",
        "act_id",
        "beat_id",
        "clip_scene_id",
    }
)


def _clean_authority_val(val: Any) -> str | None:
    if val is None or isinstance(val, (bool, Mapping, list, set, tuple)):
        return None
    s = str(val).strip()
    if not s or s.lower() in {"none", "false", "true", "{}", "[]"}:
        return None
    if re.fullmatch(r"[0-9a-f]{32,64}", s, re.I):
        return None
    if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", s, re.I):
        return None
    return s


def _format_authority_value(key: str, val: Any) -> list[str]:
    if key.casefold() in _MODEL_FACING_DENIED_AUTHORITY_KEYS:
        return []
    if isinstance(val, Mapping):
        results: list[str] = []
        for sub_k, sub_v in sorted(val.items()):
            if str(sub_k).casefold() in _MODEL_FACING_DENIED_AUTHORITY_KEYS:
                continue
            if isinstance(sub_v, Mapping):
                for leaf_k, leaf_v in sorted(sub_v.items()):
                    if str(leaf_k).casefold() in _MODEL_FACING_DENIED_AUTHORITY_KEYS:
                        continue
                    cleaned = _clean_authority_val(leaf_v)
                    if cleaned is not None:
                        results.append(f"{sub_k} {leaf_k.replace('_', ' ')}: {cleaned}")
            else:
                cleaned = _clean_authority_val(sub_v)
                if cleaned is not None:
                    results.append(f"{sub_k.replace('_', ' ')}: {cleaned}")
        return results
    cleaned = _clean_authority_val(val)
    if cleaned is not None:
        return [f"{key.replace('_', ' ')}: {cleaned}"]
    return []


def _authority_text(value: Mapping[str, Any] | None) -> str:
    if not value:
        return "authorized current environment"
    parts: list[str] = []
    for key in sorted(value):
        parts.extend(_format_authority_value(key, value[key]))
    return "; ".join(parts) or "authorized current environment"


def _silent_previous_ending_text(value: Mapping[str, Any] | None) -> str:
    if not value:
        return "all visible subjects begin with closed mouths"
    projected = project_silent_ending(value)
    if not isinstance(projected, Mapping) or not projected:
        return "all visible subjects begin with closed mouths"
    base = _authority_text(projected)
    if not base or base == "authorized current environment":
        return "all visible subjects begin with closed mouths"
    return f"{base}; all visible subjects begin with closed mouths"


def validate_silent_h3_execution_prompt(prompt: str) -> str:
    """Reject model-facing speech structures and positive speech prose."""

    for pattern in _SILENT_LEAK_PATTERNS:
        if pattern.search(prompt):
            raise H3PromptCompilationError("SILENT_EXECUTION_PROMPT_SPEECH_LEAK")
    match = _positive_silent_speech_match(prompt)
    if match is not None:
        raise H3PromptCompilationError(
            "SILENT_EXECUTION_PROMPT_SPEECH_LEAK",
            f"SILENT_EXECUTION_PROMPT_SPEECH_LEAK near {match.group(0)!r}",
        )
    return prompt


_ANY_DIALOGUE_TAG_RE = re.compile(r"<d>.*?</d>", re.S)


def validate_dialogue_occurrences(prompt: str, spec: ClipSpec) -> dict[str, int]:
    """Hard invariant: AUTHORIZED_DIALOGUE_TURN_COUNT == DIALOGUE_BLOCK_COUNT.

    Every authorized turn's exact text occurs exactly once, inside exactly
    one <d> tag, and the TOTAL number of <d> blocks in the prompt equals
    the number of authorized turns -- this is the N-turn-generic rule (1
    turn -> 1 block, A->B -> 2 blocks, A->B->A -> 3 blocks), not "at most
    one <d> in the whole prompt". A stray extra <d> block not tied to any
    authorized turn (e.g. a duplicated trailing "Dialogue execution"
    section) is caught here even if it doesn't match any turn's own exact
    text -- this is exactly the class of defect that caused the Q2-C2
    shadow-prompt failure (duplicated dialogue block -> the model spoke
    the line twice).
    """

    occurrences: dict[str, int] = {}
    for turn in sorted(spec.dialogue_turns, key=lambda item: item.order):
        tagged = f"<d>[{turn.language}] {turn.text}</d>"
        count = prompt.count(tagged)
        occurrences[hashlib.sha256(turn.text.encode("utf-8")).hexdigest()] = count
        if count != 1:
            raise H3PromptCompilationError("DIALOGUE_DUPLICATED_IN_EXECUTION_PROMPT")
        if prompt.replace(tagged, "").count(turn.text):
            raise H3PromptCompilationError("DIALOGUE_DUPLICATED_IN_EXECUTION_PROMPT")

    total_blocks = len(_ANY_DIALOGUE_TAG_RE.findall(prompt))
    if total_blocks != len(spec.dialogue_turns):
        raise H3PromptCompilationError(
            "DIALOGUE_BLOCK_COUNT_MISMATCH",
            f"DIALOGUE_BLOCK_COUNT_MISMATCH: authorized_turn_count="
            f"{len(spec.dialogue_turns)} dialogue_block_count={total_blocks}",
        )
    return occurrences


# LF2-R4T-F15-G section 16: project the previous approved ending into H3
# prose using a POSITIVE whitelist, not a denylist -- only these categories
# may reach the model. Everything else (story_state.purpose, old Beat
# objective, future event/dialogue intent, internal IDs, hashes, planner
# reasoning) is backend evidence, never video instruction, and is excluded
# by omission (nothing here reads story_state/source_clip_id/
# source_candidate_id/confirmation_mode/evidence at all).
_TRUSTWORTHY_ENDING_PROVENANCE = frozenset({"OBSERVED", "HUMAN_CONFIRMED"})


def _previous_ending_whitelist_text(value: Mapping[str, Any] | None) -> str:
    if not value:
        return "authorized current environment"
    clauses: list[str] = []
    description = str(value.get("description") or "").strip()
    if description:
        clauses.append(description.rstrip("."))
    environment = value.get("environment_state")
    if isinstance(environment, Mapping):
        for key in sorted(environment):
            if key.casefold() in _MODEL_FACING_DENIED_AUTHORITY_KEYS:
                continue
            item = _clean_authority_val(environment[key])
            if item:
                clauses.append(f"{key.replace('_', ' ')}: {item}")
    camera = value.get("camera_state")
    if isinstance(camera, Mapping):
        camera_description = str(camera.get("description") or "").strip()
        if camera_description:
            clauses.append(f"previous camera state: {camera_description}")
    continuity = str(value.get("continuity_notes") or "").strip()
    if continuity:
        clauses.append(f"continuity: {continuity}")
    provenance = str(value.get("ending_state_provenance") or "")
    if provenance in _TRUSTWORTHY_ENDING_PROVENANCE:
        boundary = value.get("speaker_boundary")
        if isinstance(boundary, Mapping):
            if boundary.get("all_mouths_closed_at_boundary") is True:
                clauses.append("all mouths were closed at the previous boundary")
            elif boundary.get("active_speaker_at_boundary"):
                active_spk = str(boundary["active_speaker_at_boundary"]).strip()
                if active_spk:
                    clauses.append(
                        f"speaker {active_spk} was mid-utterance "
                        "at the previous boundary"
                    )
    return "; ".join(clauses) or "authorized current environment"


def _present_bindings(spec: ClipSpec) -> list[Any]:
    """Bindings for characters actually present in this Clip.

    A bound-but-absent character (present_subject_keys narrower than the
    full roster) must never get a <Subject N> tag in the prompt -- doing so
    would claim a Picture reference that was never injected (see
    workflows/injector.py / speaker_binding.py's presence filtering), which
    the reference-authority parity check correctly rejects.
    """
    present = set(spec.present_subject_keys)
    bindings = spec.bindings if not present else tuple(
        binding for binding in spec.bindings if binding.speaker_key in present
    )
    return sorted(bindings, key=lambda item: item.subject_index)


def build_h3_speaker_token_map(spec: ClipSpec) -> dict[str, str]:
    """Target-local ``(Sx)`` assignment, per the official rule (ref-en.txt
    section 5.4 / base-en.txt section 4.4): "Assign (Sx) once according to
    the order of actual vocal events in the target video." Reuse the
    corresponding ID at every vocal event by that same speaker.

    This is H3-target-local, NOT backend identity. It is rebuilt fresh from
    THIS Clip/segment's own ``dialogue_turns`` order on every compile and
    must never be persisted, cached across Clips, or treated as Character
    identity -- the same internal ``speaker_key`` can map to a different
    ``(Sx)`` in a different target Clip depending on who speaks first
    there. Backend identity/binding stability lives entirely in
    ``speaker_key``/``SpeakerBinding``, never in this map.
    """
    ordered = sorted(spec.dialogue_turns, key=lambda item: item.order)
    mapping: dict[str, str] = {}
    for turn in ordered:
        if turn.speaker_key not in mapping:
            mapping[turn.speaker_key] = f"(S{len(mapping) + 1})"
    return mapping


def _subject_definitions(
    spec: ClipSpec,
    *,
    active: set[str],
    audio_tags: Mapping[str, str],
    speaker_tokens: Mapping[str, str],
) -> str:
    lines: list[str] = []
    for binding in _present_bindings(spec):
        pictures = ", ".join(binding.picture_tags) or "the locked visual reference"
        line = f"<Subject {binding.subject_index}> is {binding.character_label} from {pictures}."
        if binding.speaker_key in active:
            tag = audio_tags.get(binding.speaker_key)
            token = speaker_tokens.get(binding.speaker_key)
            if tag and token:
                line += f" {tag} is the voice-timbre reference for <Subject {binding.subject_index}> {token}."
        lines.append(line)
    return "\n".join(lines)


def _append_vocal_events(soundscape: str, events: tuple[str, ...]) -> str:
    """LF2-R4T-F14-G: ``intentional_vocal_events`` content (e.g. a deliberate
    gasp/laugh) was previously used only to select SPEECH vs SILENT mode
    (see ``project_h3_execution_prompt``'s ``mode`` computation) -- the event
    text itself never reached any of the six sections. Appended here,
    case-insensitive-substring-deduplicated against the already-authored
    ``spec.audio`` prose so an event the LLM already described in ambience
    text is never repeated verbatim.
    """
    additions = [
        event for event in events
        if event and event.strip() and event.strip().casefold() not in soundscape.casefold()
    ]
    if not additions:
        return soundscape
    return f"{soundscape} Distinct nonverbal vocalizations occur: {'; '.join(additions)}."


def _turn_scoped_listener_rule(spec: ClipSpec) -> str:
    """LF2-R4T-F14-G-R: G's fix protected only a Subject who NEVER speaks in
    the Clip (a permanent bystander). That is insufficient for a genuine
    multi-turn exchange (A -> B -> A): during B's turn, A is a listener too,
    even though A also speaks earlier/later in the same Clip. This compact,
    Clip-level (not per-turn-repeated) rule covers every present Subject for
    every turn, using the existing per-turn Subject/(Sn)/Audio/<d>
    association (already emitted per dialogue line) to identify who is
    actually active at any given moment -- no per-line repetition needed.
    NOT_APPLICABLE (empty string) when there is only one present Subject
    (nothing to listen).
    """
    if len(_present_bindings(spec)) <= 1:
        return ""
    return (
        " During each spoken turn, only the active Subject named immediately before that turn's "
        "<d> line articulates speech; every other present Subject keeps their lips fully closed and "
        "does not form speech syllables, though they may react physically."
    )


def _handoff_rule(active_speakers_in_order: tuple[str, ...]) -> str:
    """LF2-R4T-F14-G-R: a distinct behavioral handoff semantic, separate
    from the turn-scoped listener rule -- only emitted when the Clip's
    dialogue turns actually include more than one distinct active speaker
    (a real handoff occurs). A same-speaker-only continuation never receives
    a fake speaker-switch instruction.
    """
    if len(set(active_speakers_in_order)) <= 1:
        return ""
    return (
        " When a different Subject becomes the active speaker, the previous speaker's mouth closes "
        "before the new speaker begins."
    )


def _present_subject_keys_was_backend_inferred(spec: ClipSpec) -> bool:
    """B2-R1B: distinguishes an EXPLICIT presence declaration (an LLM
    proposal that named ``present_subject_keys`` itself, or a caller who set
    it directly -- ``field_provenance`` absent or anything other than
    ``"BACKEND_COMPILER"``) from a DETERMINISTIC INFERENCE
    (``execution_contract.py``'s active-speaker-only fallback, tagged
    ``field_provenance["present_subject_keys"] == "BACKEND_COMPILER"`` on the
    compiled ``ExecutableClipSpec``).

    Only the latter is ever softened by ``_absent_character_labels`` below --
    an explicit narrowing (or no provenance information at all, e.g. a
    directly-constructed ``ClipSpec`` in a test) remains fully authoritative,
    exactly as before this fix, per the pre-existing
    ``test_absent_character_identity_leak_guard_rejects_compile`` contract.
    """
    provenance = getattr(spec, "field_provenance", None)
    if not isinstance(provenance, Mapping):
        return False
    return provenance.get("present_subject_keys") == "BACKEND_COMPILER"


def _absent_character_labels(spec: ClipSpec) -> list[str]:
    """Section 4/5/7 (B2-R1B): "not in present_subject_keys" is NOT the same
    concept as "genuinely absent from this Clip". When ``present_subject_keys``
    was itself only a deterministic, active-speaker-only INFERENCE (never an
    explicit declaration), a known/bound character with no dialogue this
    render may still be legitimately, silently present -- see the B2-R1A root
    cause analysis (``acceptance_runs/phase_b2_r1a_character_presence_diagnostic_*``).
    Such a character is KNOWN_AND_RESOLVABLE (present in ``spec.bindings``,
    with valid Speaker/Subject/Audio identity) and must never be reported as
    an absent-character leak risk purely because they did not speak. A
    genuinely unbound/unknown name is a different, structurally distinct
    failure (``PRESENT_SUBJECT_KEYS_UNRESOLVED`` / unbound-speaker
    validation elsewhere) and is unaffected by this softening."""
    present = set(spec.present_subject_keys)
    if not present:
        return []
    absent_bindings = [binding for binding in spec.bindings if binding.speaker_key not in present]
    if not absent_bindings:
        return []
    if _present_subject_keys_was_backend_inferred(spec):
        return []
    return [binding.character_label for binding in absent_bindings]


def _reject_absent_character_identity_leak(spec: ClipSpec, objective_line: str) -> None:
    """LF2-R4T-F14-G-R: ``spec.purpose``/``spec.story_intent`` are free-form
    creative prose that can legitimately reference an absent character as
    narrative context (e.g. "Luca is alone; Alberto has not arrived yet.")
    -- rendering that text verbatim into ``detailed_description`` (this
    batch's new dramatic-objective projection) can leak a bound-but-absent
    character's identity into the model-facing prompt, exactly the hazard
    the reference-authority parity check exists to prevent (see
    ``test_lf2_r4t_prompt_closure_r2.py::test_present_subject_keys_excludes_absent_character_picture``,
    a real production invariant discovered via a live R1/R2 ComfyUI
    acceptance run). Checked as a whole-word, case-insensitive match on
    each absent binding's exact ``character_label`` -- never a fuzzy or
    partial-word match, so an unrelated common-word overlap cannot trip it.
    """
    for label in _absent_character_labels(spec):
        if re.search(rf"\b{re.escape(label)}\b", objective_line, re.I):
            raise H3PromptCompilationError(
                "ABSENT_CHARACTER_IDENTITY_LEAK_IN_DRAMATIC_OBJECTIVE",
                f"purpose/story_intent references absent character '{label}' -- "
                "an absent character's identity must never reach the model-facing prompt.",
            )


_MACRO_SPEECH_PHRASES = (
    r"\bin\s+one\s+uninterrupted\s+breath\b",
    r"\bspeaks?\s+continuously\b",
    r"\bfinishes?\s+the\s+whole\s+line\b",
    r"\bdelivers?\s+the\s+entire\s+(?:speech|monologue|line)\b",
    r"\buninterrupted\s+monologue\b",
    r"\brecounts?\s+the\s+whole\s+afternoon\b",
    # LF2 "H3 Production Studio" Q4 repair: defense-in-depth only (the
    # primary fix is not authoring open-ended vocal-continuation prose in
    # the first place -- see production/speech_contract.py's SpeechBeat
    # planning). Scoped to VOCAL/LEXICAL continuation specifically -- must
    # never match harmless physical/camera continuation prose such as
    # "continues walking", "the camera continues its slow dolly", or "the
    # light continues across the harbor".
    r"\bcontinues?\s+(?:talking|speaking|explaining|recounting|narrating|describing)\b",
    r"\bcontinues?\s+(?:his|her|their)\s+(?:account|explanation|story|monologue|speech)\b",
    r"\bkeeps?\s+(?:talking|speaking|explaining)\b",
    r"\bbegins?\s+(?:recounting|a\s+long\s+(?:explanation|story))\b",
    r"\bthe\s+whole\s+(?:story|afternoon|account)\b",
    r"\bmore\s+to\s+(?:say|tell)\b",
    r"\bcontinues?\s+(?:in|into)\s+the\s+next\b",
)


def _clean_model_facing_text(text: str) -> str:
    if not text:
        return ""
    for pat in _MACRO_SPEECH_PHRASES:
        text = re.sub(pat, "", text, flags=re.I)
    text = re.sub(r"\bevent-\d+\s*", "", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


# F15-G Audio Authority: non_diegetic_music: is authorized MUSIC intent
# only -- never speech/vocal semantics (that would misrepresent a music
# cue as a licence to speak). Defense-in-depth guard: if the planner's
# music_intent text contains a vocal-content indicator, fall back to
# "N/A" rather than emit unverified vocal intent into the prompt. The
# primary safeguard remains ProductAudioPlan's VOCAL_CONTENT_POLICY
# check on the actual delivered asset (production/product_audio.py).
_VOCAL_MUSIC_INDICATORS_RE = re.compile(
    r"\b(?:lyrics?|sung|singing|singer|vocals?|choir|chant(?:ing)?|voice(?:s)?)\b", re.I
)


def _resolve_music_intent_line(music_intent: str | None) -> str:
    cleaned = _clean_model_facing_text(music_intent or "")
    if not cleaned or _VOCAL_MUSIC_INDICATORS_RE.search(cleaned):
        return "N/A"
    return cleaned


# NOTE: V2 no longer builds its camera/framing prose by serializing
# director_prose() (V1's independent-source concatenation) and then
# regex-stripping labels/duplicates off the result -- that
# serialize-then-scrub pattern is exactly what produced the corrupted
# fragments observed in the R1 V2 render. `director_prose_v2`
# (production/director.py) now resolves single ownership per
# camera/framing concept directly from typed authority, so
# resolve_execution_intent's `intent.camera` is already clean for V2 and
# is used as-is (see `_v2_speech_detailed_description`). Only the one
# transition-language default-phrase regex remains, because
# h3_prompt_semantic_coverage.py imports it to know that phrase is
# legitimately absent under V2's policy, not because anything here still
# scrubs it from already-serialized text.
_V2_AUTHORIZED_TRANSITION_LEAK_RE = re.compile(
    r"\s*Preserve the authorized transition into and out of this Clip\.", re.I
)
_V2_SOUNDSCAPE_DIALOGUE_LEAK_RE = re.compile(
    r"\s*(?:under|beneath|during)\s+the\s+(?:dialogue|conversation)\b\.?"
    r"|\s*while\s+they\s+(?:talk|speak)\b\.?",
    re.I,
)


def _v2_soundscape_line(audio_policy: str) -> str:
    """V2: overall_soundscape: must be pure sound, never framed relative
    to lexical speech ("under the dialogue", "while they talk")."""
    text = _V2_SOUNDSCAPE_DIALOGUE_LEAK_RE.sub("", audio_policy)
    return re.sub(r"\s+", " ", text).strip()


def _v2_summary_line(spec: ClipSpec, *, role: str, has_audio_reference: bool) -> str:
    """V2: a real official summary -- task-prefixed, describes the target
    video and its reference relationships, never an execution command,
    never containing exact dialogue text."""
    base_prefix = "video continuation" if role == "CONTINUE" else "reference generation"
    prefix = f"{base_prefix} + audio reference" if has_audio_reference else base_prefix
    description = _clean_model_facing_text(spec.purpose) or _clean_model_facing_text(spec.story_intent)
    if not description:
        description = "the current scene, using the referenced Subject identities and voice timbre."
    return f"[{prefix}] {description}"


def _v2_speech_detailed_description(
    spec: ClipSpec,
    intent: ResolvedExecutionIntent,
    dlg_lines_by_order: Mapping[int, str],
) -> str:
    """V2 SPEECH-branch detailed_description: natural ordered audiovisual
    prose (physical setup -> exact <d> event -> positive physical
    closure), never a numeric dialogue-duration-range 'Execution
    timeline:' block -- that numeric window is a real, evidenced
    suspect for inviting H3 to keep vocalizing past the authorized line
    (see R1 forensic evidence). Backend timing/feasibility authority is
    unaffected -- it is computed exactly as before, just not serialized
    here."""
    story_action = re.sub(r"^Dramatic objective:\s*", "", intent.story_action)
    # intent.camera is already clean under V2 -- resolve_execution_intent
    # dispatches to director_prose_v2 (single-owner assembly, no
    # backend-label leakage) when prompt_profile is V2, so no
    # serialize-then-regex-scrub step is needed here anymore.
    camera = intent.camera.strip()
    environment_line = intent.environment_clause.strip()
    dialogue_prose = " ".join(dlg_lines_by_order[order] for order in sorted(dlg_lines_by_order))
    ending = _clean_model_facing_text(spec.ending_state)
    closure = (
        f"The speaker's mouth closes as the ending state settles: {ending}"
        if ending
        else "The speaker finishes and their mouth closes."
    )
    performance = intent.performance.strip()
    closing_clause = f"{closure} {performance}".strip()
    setup = f"{story_action} {camera}"
    if environment_line:
        setup = f"{setup} {environment_line}."
    return f"{setup}\n{dialogue_prose} {closing_clause}".strip()


def _dramatic_objective_line(spec: ClipSpec) -> str:
    """LF2-R4T-F14-G-R: ``spec.purpose``/``spec.story_intent`` are REQUIRED,
    non-empty render-facing dramatic-direction authority (architecture
    decision: they must reach the live H3 prompt, not merely exist
    pre-compile) -- previously never referenced anywhere in this compiler.
    Rendered as one leading sentence, identical placement in both SILENT and
    SPEECH branches, so ``SCHEDULED_DRAMATIC_OBJECTIVE`` coverage can verify
    exact presence deterministically. This also closes
    ``DialogueArcSegmentPlan.micro_objective``, which already maps into
    these two fields (``planning.py``).
    """
    cleaned_purpose = _clean_model_facing_text(spec.purpose)
    cleaned_story_intent = _clean_model_facing_text(spec.story_intent)
    return f"Dramatic objective: {cleaned_purpose} {cleaned_story_intent}".strip()


def _continuity_retention_line(spec: ClipSpec, *, continuity: str | None = None) -> str:
    """LF2-R4T-F14-G-R: ``spec.continuity`` (REQUIRED, non-empty on every
    ClipSpec) previously had zero consumer anywhere in the live compiler --
    only the generic per-Subject ``fully_preserved`` identity-lock lines
    existed in ``retention_analysis``. This appends the Clip's own authored
    continuity instruction as an additional, separate line -- the existing
    identity-lock lines are never replaced or duplicated.
    """
    return f"Additional authored continuity: {continuity or spec.continuity}"


def _delivery_prefix(turn: Any) -> str:
    """LF2-R4T-F14-G-R: a dialogue turn's ``delivery`` tuple is authored
    performance direction (see ``system_prompts.py``: "you decide only the
    dramatic moment, delivery and surrounding performance"), distinct from
    the exact authored dialogue text -- rendered immediately before the
    turn's ``<d>`` fragment, never inside the tag itself, so exact-dialogue-
    text checks remain unaffected.
    """
    speech_rate = getattr(turn, "speech_rate", None)
    delivery_intent = getattr(turn, "delivery_intent", None)
    if speech_rate is not None:
        return f"(speech rate: {speech_rate_prose(speech_rate)}) "
    if delivery_intent is not None:
        return f"(delivery: {delivery_intent_prose(delivery_intent)}) "
    delivery = tuple(getattr(turn, "delivery", ()) or ())
    if not delivery:
        return ""
    return f"(delivery: {', '.join(delivery)}) "


def _performance_prefix(turn: Any) -> str:
    """Materialize authored performance direction without changing dialogue."""
    details = []
    for label, field in (
        ("performance", "performance_intent"),
        ("subtext", "subtext"),
        ("listener behavior", "listener_behavior"),
        ("relationship change", "relationship_delta_target"),
        ("body action", "body_action"),
    ):
        value = str(getattr(turn, field, "") or "").strip()
        if value:
            details.append(f"{label}: {value}")
    return f"({' ; '.join(details)}) " if details else ""


def _utterance_state_prefix(turn: Any) -> str:
    state = str(getattr(turn, "utterance_state", "COMPLETE"))
    if state == "INTERRUPTED":
        return "The utterance stops unfinished exactly at the authored text; do not invent its missing ending. "
    if state == "TRAILING_OFF":
        return "The utterance trails off exactly at the authored text; do not complete or paraphrase it. "
    return ""


def _interruption_prefix(turn: Any) -> str:
    target = getattr(turn, "interrupts_turn_order", None)
    if target is None:
        return ""
    return (
        f"After a brief quiet handoff, this speaker interrupts unfinished turn {target}; "
        "only this speaker's mouth is active now. "
    )


def resolve_target_participation(
    spec: ClipSpec,
    *,
    speaker_audio_tags: Mapping[str, str] | None = None,
) -> ResolvedTargetParticipationPlan:
    """Structural, typed current-target speaker-role authority.

    For every visible Character in the CURRENT H3 target, resolve exactly
    one role -- ACTIVE_SPEAKER / SILENT_LISTENER / SILENT_ACTOR /
    NONVERBAL_VOCAL_ACTOR -- derived ONLY from typed authority
    (``spec.dialogue_turns``, ``spec.present_subject_keys``,
    ``spec.intentional_vocal_events``), never from raw LLM/Story prose.
    This is the PRIMARY current-speaker authority: the resolved
    ``story_action``/``performance`` prose in ``resolve_execution_intent``
    is generated FROM this plan; free-form sanitization
    (``_enforce_speaker_action_consistency`` in execution_contract.py,
    the silent-speech regex scans here) remains defense-in-depth on top of
    it, not the primary correctness mechanism.

    Closed-world rule: authorized ``DialogueEvent``s (``dialogue_turns``)
    plus authorized nonverbal vocal events are the COMPLETE current vocal
    authority for this target. Nothing else may grant current speech.
    """
    bindings = _present_bindings(spec)
    ordered_turns = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
    speaker_tokens = build_h3_speaker_token_map(spec)
    active_speaker_keys = {turn.speaker_key for turn in ordered_turns}
    turns_by_speaker: dict[str, tuple[int, ...]] = {}
    for turn in ordered_turns:
        turns_by_speaker[turn.speaker_key] = (
            *turns_by_speaker.get(turn.speaker_key, ()), turn.order,
        )

    # Nonverbal vocal events carry no per-character binding in the current
    # schema (Clip-level free text, ``spec.intentional_vocal_events``).
    # Conservative, non-speculative rule: only assignable when there is
    # exactly one present character who is not already an active speaker
    # -- an ambiguous multi-listener case falls back to SILENT_LISTENER
    # rather than guessing which Character vocalized. This mirrors the
    # plan's own instruction not to build speculative authority beyond
    # what current qualification evidence (Q1/Q2) actually needs.
    non_speaking = [b for b in bindings if b.speaker_key not in active_speaker_keys]
    nonverbal_actor_key: str | None = None
    if spec.intentional_vocal_events and len(non_speaking) == 1:
        nonverbal_actor_key = non_speaking[0].speaker_key

    participations: list[CharacterTargetParticipation] = []
    for binding in bindings:
        is_speaker = binding.speaker_key in active_speaker_keys
        if is_speaker:
            role = "ACTIVE_SPEAKER"
        elif binding.speaker_key == nonverbal_actor_key:
            role = "NONVERBAL_VOCAL_ACTOR"
        else:
            role = "SILENT_LISTENER" if len(bindings) > 1 else "SILENT_ACTOR"
        participations.append(
            CharacterTargetParticipation(
                character_label=binding.character_label,
                subject_index=binding.subject_index,
                picture_slot_indexes=tuple(binding.picture_slot_indexes or ()),
                role=role,
                is_active_speaker=is_speaker,
                speaker_key=binding.speaker_key,
                target_local_speaker_token=speaker_tokens.get(binding.speaker_key),
                audio_slot_index=binding.audio_slot_index if is_speaker else None,
                authorized_dialogue_turns=turns_by_speaker.get(binding.speaker_key, ()),
                physical_mouth_owner=is_speaker,
            )
        )

    active_labels = tuple(p.character_label for p in participations if p.is_active_speaker)
    silent_labels = tuple(
        p.character_label for p in participations if p.role == "SILENT_LISTENER"
    )
    return ResolvedTargetParticipationPlan(
        participations=tuple(participations),
        active_speaker_labels=active_labels,
        silent_listener_labels=silent_labels,
        boundary_switch=False,
    )


def _reject_participation_speech_leak(
    participation: ResolvedTargetParticipationPlan, story_action: str
) -> None:
    """Defense-in-depth: the resolved story_action prose must never assign
    positive speech behavior to a Character this target's typed
    participation authority did NOT resolve as an active speaker."""
    for item in participation.participations:
        if item.is_active_speaker:
            continue
        pattern = re.compile(
            rf"\b{re.escape(item.character_label)}\s+"
            r"(?:speaks?|talks?|is\s+speaking|is\s+talking|begins?\s+speaking)\b",
            re.I,
        )
        if pattern.search(story_action):
            raise H3PromptCompilationError(
                "TARGET_PARTICIPATION_SPEECH_LEAK",
                f"TARGET_PARTICIPATION_SPEECH_LEAK: '{item.character_label}' is "
                f"role={item.role} for this target but story_action assigns it "
                "positive speech behavior.",
            )


class ContinuationEndingStateConflict(H3PromptCompilationError):
    def __init__(self, message: str) -> None:
        super().__init__("CONTINUATION_ENDING_STATE_CONFLICT", message)


def resolve_continuation_boundary(
    *,
    previous_approved_ending: Mapping[str, Any] | None,
    current_active_speaker_key: str | None,
    current_active_speaker_label: str | None,
) -> dict[str, Any]:
    """Structural CONTINUE speaker-handoff boundary authority.

    Resolves: previous speaker finishes -> previous speaker's mouth closes
    -> brief silent boundary where timing permits -> current first speaker
    activates -> current speaker says the current DialogueEvent. Never
    copies raw "speaking"/"mid-speech"/"mouth-open" prose forward from the
    previous Clip's ending state -- only trusted canonical physical
    continuity (position/pose/environment) projects forward; previous
    VOCAL state is always resolved fresh at this boundary, never inherited
    verbatim. If the previous Clip's own ending-state fields disagree with
    each other, fail closed (``CONTINUATION_ENDING_STATE_CONFLICT``)
    rather than asking H3 to resolve contradictory continuity.
    """
    boundary: Mapping[str, Any] = {}
    if previous_approved_ending:
        raw_boundary = previous_approved_ending.get("speaker_boundary")
        if isinstance(raw_boundary, Mapping):
            boundary = raw_boundary

    previous_last_speaker = str(boundary.get("last_speaker") or "") or None
    all_mouths_closed = boundary.get("all_mouths_closed_at_boundary")
    active_at_boundary = boundary.get("active_speaker_at_boundary")

    if all_mouths_closed is True and active_at_boundary:
        raise ContinuationEndingStateConflict(
            "CONTINUATION_ENDING_STATE_CONFLICT: previous ending claims "
            "all_mouths_closed_at_boundary=True AND "
            f"active_speaker_at_boundary={active_at_boundary!r} simultaneously."
        )

    # Previous vocal state is ALWAYS terminated at this boundary -- the
    # current target resolves its own speaker authority independently.
    previous_speaker_closed = True
    boundary_switch = bool(
        previous_last_speaker
        and current_active_speaker_label
        and previous_last_speaker != current_active_speaker_label
    )
    return {
        "previous_last_speaker": previous_last_speaker,
        "current_first_speaker": current_active_speaker_label,
        "previous_speaker_closed": previous_speaker_closed,
        "silent_boundary": "RESOLVED",
        "current_speaker_activation": "PASS" if current_active_speaker_key else "N/A",
        "boundary_switch": boundary_switch,
    }


class ResolvedExecutionIntent(BaseModel):
    """One resolved, model-facing execution projection.

    LF2-R4T-F15-G: the real Clip 13 prompt that motivated this milestone
    concatenated multiple semi-authoritative raw fields (story purpose,
    previous story_state, camera prose, director prose, transition prose)
    directly into the H3 prompt -- producing simultaneous contradictions
    ("continuous shot" + "deliberate cut", "closed lips" + an active
    mid-speech character). This model is the single point every raw
    authority (``ClipSpec``, ``ShotIntent``, ``SceneDirectorPlan``, story
    purpose, previous ending, continuity metadata) resolves through BEFORE
    six-section prompt serialization -- raw fields remain available as
    planning/evidence data, but do not independently emit prose into the
    prompt after this point. Not persisted; an internal typed projection
    only, rebuilt fresh on every compile.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    story_action: str = Field(min_length=1)
    speech: str = ""
    performance: str = ""
    camera: str = Field(min_length=1)
    spatial_blocking: str = ""
    continuity: str = ""
    environment_clause: str = ""
    audio_policy: str = Field(min_length=1)
    music_intent: str = Field(default="N/A", min_length=1)
    mode: str = Field(min_length=1)
    has_exact_dialogue: bool = False


def resolve_execution_intent(
    spec: ClipSpec,
    *,
    speaker_audio_tags: Mapping[str, str] | None = None,
    environment_authority: Mapping[str, Any] | None = None,
    previous_approved_ending: Mapping[str, Any] | None = None,
    workflow_role: str | None = None,
    prompt_profile: str = H3_OFFICIAL_CLEAN_REF2VA_V1,
) -> ResolvedExecutionIntent:
    """Resolve every raw authority into ONE execution projection.

    Every helper called here (``_dramatic_objective_line``,
    ``director_prose``, the previous-ending projection, listener/handoff
    rules) is the SAME function ``project_h3_execution_prompt`` used before
    this refactor -- this is a genuine single resolution point, not a
    parallel reimplementation that could drift from the actual prompt.
    """

    ordered = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
    audio_tags = dict(speaker_audio_tags or {})
    speaker_tokens = build_h3_speaker_token_map(spec)
    mode = "SPEECH" if ordered or spec.intentional_vocal_events else "SILENT"
    participation = resolve_target_participation(spec, speaker_audio_tags=audio_tags)
    env = _authority_text(environment_authority)

    current_first_speaker_key = ordered[0].speaker_key if ordered else None
    current_first_speaker_label = (
        next(
            (b.character_label for b in spec.bindings if b.speaker_key == current_first_speaker_key),
            None,
        )
        if current_first_speaker_key
        else None
    )
    continuation_boundary: dict[str, Any] | None = None
    if mode == "SPEECH" and previous_approved_ending and current_first_speaker_key:
        continuation_boundary = resolve_continuation_boundary(
            previous_approved_ending=previous_approved_ending,
            current_active_speaker_key=current_first_speaker_key,
            current_active_speaker_label=current_first_speaker_label,
        )

    approved_ending = (
        _silent_previous_ending_text(previous_approved_ending)
        if mode == "SILENT"
        else _previous_ending_whitelist_text(previous_approved_ending)
    )
    if continuation_boundary and continuation_boundary["boundary_switch"]:
        # Structural boundary resolution supersedes the raw whitelist
        # speaker_boundary clause -- previous vocal state is never
        # inherited verbatim, it is always resolved fresh at this
        # boundary (see resolve_continuation_boundary's docstring).
        approved_ending = (
            f"{approved_ending}; the previous speaker's line has ended and their mouth "
            f"is closed before this moment begins"
        )
    ending_lock = (
        f" Previous approved ending (canonical continuity evidence): {approved_ending}."
        if previous_approved_ending
        else ""
    )
    objective_line = _dramatic_objective_line(spec)
    _reject_absent_character_identity_leak(spec, objective_line)
    _director_fn = (
        director_prose_v2 if prompt_profile == H3_OFFICIAL_NATIVE_REF2VA_V2 else director_prose
    )
    director_line = (
        _director_fn(
            spec.shot_intent,
            blocking=spec.spatial_blocking,
            scene_plan=spec.scene_director_plan,
        )
        if spec.shot_intent is not None
        else ""
    )
    if spec.shot_intent is not None:
        # PR-1: shot_size/camera_angle never reached either frozen prose
        # function (see director.shot_framing_authority_clause) -- appended
        # here, once, so a ClipSpec differing only in these two typed
        # fields produces a differing final camera authority.
        framing_clause = shot_framing_authority_clause(spec.shot_intent)
        if framing_clause:
            director_line = f"{director_line} {framing_clause}".strip() if director_line else framing_clause
    if director_line:
        director_line = _clean_model_facing_text(director_line)
    if mode == "SILENT" and _positive_silent_speech_match(director_line):
        director_line = ""

    if mode == "SILENT":
        silent_fields = _project_silent_freeform_fields(spec)
        camera = director_line.strip() if director_line else f"The camera uses {silent_fields['camera']}."
        story_action = (
            f"{objective_line}\n{silent_fields['style']}\n[Shot 1] {silent_fields['actions']}"
        )
        continuity = (
            f"Preserve the exact visual continuity and end state: {spec.ending_state}. "
            f"Current authority: {env}.{ending_lock}"
        )
        environment_clause = env
        performance = "The visible subjects perform quietly with naturally closed lips."
        speech = ""
        has_exact_dialogue = False
    else:
        dialogue_lines: list[str] = []
        for turn in ordered:
            tag = audio_tags.get(turn.speaker_key, "")
            speaker = next(item for item in spec.bindings if item.speaker_key == turn.speaker_key)
            token = speaker_tokens[turn.speaker_key]
            dialogue_lines.append(
                f"{_delivery_prefix(turn)}{_performance_prefix(turn)}"
                f"{_utterance_state_prefix(turn)}{_interruption_prefix(turn)}"
                f"<Subject {speaker.subject_index}> {token} {tag} says: "
                f"<d>[{turn.language}] {turn.text}</d>"
            )
        camera = director_line if director_line else spec.camera
        story_action = f"{objective_line}\n{spec.style}\n[Shot 1] {_clean_model_facing_text(spec.actions)}"
        _reject_participation_speech_leak(participation, story_action)
        _env_clause = f" {env}." if environment_authority and env != "authorized current environment" else ""
        continuity = (
            f"Preserve the authorized continuity and end state: {spec.ending_state}."
            + _env_clause
            + ending_lock
        )
        environment_clause = env if _env_clause else ""
        performance = _turn_scoped_listener_rule(spec) + _handoff_rule(tuple(turn.speaker_key for turn in ordered))
        speech = " ".join(dialogue_lines)
        has_exact_dialogue = bool(ordered)

    audio_policy = _append_vocal_events(spec.audio, spec.intentional_vocal_events)
    music_intent = _resolve_music_intent_line(getattr(spec, "music_intent", None))

    return ResolvedExecutionIntent(
        story_action=story_action,
        speech=speech,
        performance=performance,
        camera=camera,
        continuity=continuity,
        environment_clause=environment_clause,
        audio_policy=audio_policy,
        music_intent=music_intent,
        mode=mode,
        has_exact_dialogue=has_exact_dialogue,
    )


_TRANSITION_CONTINUOUS_MARKERS = ("continuous", "seamless")
_TRANSITION_CUT_MARKERS = ("deliberate cut", "reaction cut", "match cut")
_CAMERA_STATIC_MARKER = "holds a static shot"
_CAMERA_MOVEMENT_MARKERS = (
    "pushes in", "pulls out", "pans", "tilts", "trucks", "arcs",
    "handheld drift", "pull focus",
)


def validate_resolved_execution_intent(
    intent: ResolvedExecutionIntent, spec: ClipSpec, *, speech_requirement: str = "OPTIONAL"
) -> list[str]:
    """Deterministic, objective contradiction gate on the RESOLVED intent.

    Runs after ``resolve_execution_intent`` and before six-section
    serialization. Defense in depth only: every check here targets a
    contradiction class the resolver's own construction already makes
    structurally unlikely (single camera authority, single transition
    clause, ending-state contradictions caught upstream by
    ``validate_ending_state_consistency``) -- this exists to catch a future
    regression that reintroduces a second raw-prose contributor, not to do
    subjective artistic scoring.
    """
    errors: list[str] = []
    camera_cf = intent.camera.casefold()

    if speech_requirement == "REQUIRED" and not intent.has_exact_dialogue:
        errors.append("RESOLVED_INTENT_REQUIRED_SPEECH_NO_EXACT_DIALOGUE")
    if speech_requirement == "FORBIDDEN" and intent.has_exact_dialogue:
        errors.append("RESOLVED_INTENT_FORBIDDEN_SPEECH_HAS_DIALOGUE")
    if intent.mode == "SILENT":
        for axis_name, axis_text in (
            ("story_action", intent.story_action),
            ("performance", intent.performance),
            ("continuity", intent.continuity),
        ):
            if _positive_silent_speech_match(axis_text):
                errors.append(f"RESOLVED_INTENT_SILENT_POSITIVE_SPEECH_LEAK:{axis_name}")

    # director_prose() legitimately mixes these markers when transition_in
    # and transition_out differ ("Enter through the authorized continuous
    # continuation; leave through the authorized deliberate cut.") -- that
    # phrasing itself proves the two markers describe two DIFFERENT
    # boundaries, not a contradiction at the SAME one. Only the
    # same-boundary phrasing ("Keep this shot continuous through both
    # boundaries" / "Use an authorized X at the shot boundary") asserts a
    # single resolved transition; a cut marker co-occurring with THAT is
    # the real contradiction this check targets.
    has_continuous = any(marker in camera_cf for marker in _TRANSITION_CONTINUOUS_MARKERS)
    has_cut = any(marker in camera_cf for marker in _TRANSITION_CUT_MARKERS)
    same_boundary_phrasing = "enter through the authorized" not in camera_cf
    if has_continuous and has_cut and same_boundary_phrasing:
        errors.append("RESOLVED_INTENT_CONTINUOUS_AND_CUT_SAME_BOUNDARY")

    is_static = _CAMERA_STATIC_MARKER in camera_cf
    has_movement = any(marker in camera_cf for marker in _CAMERA_MOVEMENT_MARKERS)
    if is_static and has_movement:
        errors.append("RESOLVED_INTENT_STATIC_AND_MOVING_CAMERA_SAME_SHOT")

    continuity_cf = intent.continuity.casefold()
    if "all mouths were closed" in continuity_cf and "was mid-utterance" in continuity_cf:
        errors.append("RESOLVED_INTENT_MOUTH_CLOSED_AND_ACTIVE_SPEAKER_SAME_BOUNDARY")

    return errors


def project_h3_execution_prompt(
    spec: ClipSpec,
    *,
    speaker_audio_tags: Mapping[str, str] | None = None,
    environment_authority: Mapping[str, Any] | None = None,
    previous_approved_ending: Mapping[str, Any] | None = None,
    workflow_role: str | None = None,
    sampled_duration_sec: float | None = None,
    trimmed_context_sec: float | None = None,
    effective_new_footage_sec: float | None = None,
    speech_requirement: str = "OPTIONAL",
    prompt_profile: str = H3_OFFICIAL_CLEAN_REF2VA_V1,
) -> H3ExecutionPromptResult:
    """Compile the validated ClipSpec into official H3 six-section prose.

    LF2-R4T-F15-G: routes through ``resolve_execution_intent`` (one
    resolved projection) and ``validate_resolved_execution_intent`` (the
    final contradiction gate) before serializing the six sections -- no
    raw authority independently emits prose past this point.
    """

    silent_audio_errors = validate_silent_text_audio(spec)
    if silent_audio_errors:
        raise H3PromptCompilationError(
            "SILENT_EXECUTION_PROMPT_SPEECH_LEAK",
            "SILENT_EXECUTION_PROMPT_SPEECH_LEAK: " + "; ".join(silent_audio_errors),
        )

    ordered = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
    active = {turn.speaker_key for turn in ordered}
    audio_tags = dict(speaker_audio_tags or {})
    speaker_tokens = build_h3_speaker_token_map(spec)
    subjects = _subject_definitions(
        spec, active=active, audio_tags=audio_tags, speaker_tokens=speaker_tokens
    )

    intent = resolve_execution_intent(
        spec,
        speaker_audio_tags=speaker_audio_tags,
        environment_authority=environment_authority,
        previous_approved_ending=previous_approved_ending,
        workflow_role=workflow_role,
        prompt_profile=prompt_profile,
    )
    contradiction_errors = validate_resolved_execution_intent(
        intent, spec, speech_requirement=speech_requirement
    )
    if contradiction_errors:
        raise H3PromptCompilationError(
            "RESOLVED_EXECUTION_INTENT_CONTRADICTION",
            "RESOLVED_EXECUTION_INTENT_CONTRADICTION: " + "; ".join(contradiction_errors),
        )

    mode = intent.mode
    role = (workflow_role or "START").upper()
    continuity_line = _continuity_retention_line(spec)

    if mode == "SILENT":
        silent_fields = _project_silent_freeform_fields(spec)
        timeline = materialize_target_timeline(
            spec,
            effective_duration_sec=effective_new_footage_sec or sampled_duration_sec,
            workflow_role=workflow_role,
        )
        detailed = (
            f"{intent.story_action}\n{intent.camera} {intent.continuity} {intent.performance}\n"
            f"Execution timeline:\n{timeline.to_timeline_prose()}"
        )
        sections = (
            f"subject_definitions:\n{subjects}",
            f"summary:\n[{'video continuation' if role == 'CONTINUE' else 'reference generation'}] Continue the same authorized visual moment.",
            "retention_analysis:\n" + "\n".join(
                f"<Subject {binding.subject_index}>: fully_preserved - preserve identity, clothing, pose continuity, and physical proportions."
                for binding in _present_bindings(spec)
            ) + f"\n{_continuity_retention_line(spec, continuity=silent_fields['continuity'])}",
            f"detailed_description:\n{detailed}",
            f"overall_soundscape:\n{intent.audio_policy}",
            f"non_diegetic_music:\n{intent.music_intent}",
        )
        text = "\n\n".join(sections)
        validate_silent_h3_execution_prompt(text)
        occurrences: dict[str, int] = {}
    else:
        dlg_lines_by_order: dict[int, str] = {}
        for turn in ordered:
            tag = audio_tags.get(turn.speaker_key, "")
            speaker = next(item for item in spec.bindings if item.speaker_key == turn.speaker_key)
            token = speaker_tokens[turn.speaker_key]
            dlg_lines_by_order[turn.order] = (
                f"{_delivery_prefix(turn)}{_performance_prefix(turn)}"
                f"{_utterance_state_prefix(turn)}{_interruption_prefix(turn)}"
                f"<Subject {speaker.subject_index}> {token} {tag} says: "
                f"<d>[{turn.language}] {turn.text}</d>"
            )

        timeline = materialize_target_timeline(
            spec,
            effective_duration_sec=effective_new_footage_sec or sampled_duration_sec,
            workflow_role=workflow_role,
            speaker_audio_tags=audio_tags,
            speaker_tokens=speaker_tokens,
            dialogue_lines=dlg_lines_by_order,
        )
        if prompt_profile == H3_OFFICIAL_NATIVE_REF2VA_V2:
            # V2: backend timing/feasibility (``timeline``) is still
            # computed above -- only its numeric duration-range
            # serialization into the model-facing prompt is dropped.
            detailed = _v2_speech_detailed_description(spec, intent, dlg_lines_by_order)
        else:
            detailed = (
                f"{intent.story_action} {intent.camera} {intent.continuity} "
                f"{intent.performance}\nExecution timeline:\n{timeline.to_timeline_prose()}"
            )
        # Official ref-en.txt section 4.2: every <Audio N> actually defined
        # in subject_definitions requires its OWN retention_analysis line,
        # distinct from the Subject's own fully_preserved line -- previously
        # omitted entirely. `reference` is the correct relationship marker
        # for our voice-timbre-only use case (we never copy/reuse the
        # reference audio's own waveform/content) -- never `fully_copy`.
        # ref-en.txt section 5.4: "Do not write (Sx) in retention_analysis"
        # -- the official worked example's Audio retention line names the
        # Subject only, never the speaker token.
        audio_retention_lines = "\n".join(
            f"{audio_tags[speaker_key]}: reference - guides the voice timbre and delivery of "
            f"<Subject {next(b.subject_index for b in spec.bindings if b.speaker_key == speaker_key)}> "
            f"without copying the original signal."
            for speaker_key in dict.fromkeys(turn.speaker_key for turn in ordered)
            if audio_tags.get(speaker_key)
        )
        if prompt_profile == H3_OFFICIAL_NATIVE_REF2VA_V2:
            summary_line = _v2_summary_line(
                spec, role=role, has_audio_reference=bool(audio_retention_lines)
            )
            soundscape_line = _v2_soundscape_line(intent.audio_policy)
        else:
            summary_line = (
                f"[{'video continuation' if role == 'CONTINUE' else 'reference generation'}] "
                "Execute the current visual and spoken moment."
            )
            soundscape_line = intent.audio_policy
        sections = (
            f"subject_definitions:\n{subjects}",
            f"summary:\n{summary_line}",
            "retention_analysis:\n" + "\n".join(
                f"<Subject {binding.subject_index}>: fully_preserved - preserve the locked identity and physical mouth of the subject."
                for binding in _present_bindings(spec)
            ) + (f"\n{audio_retention_lines}" if audio_retention_lines else "") + f"\n{continuity_line}",
            f"detailed_description:\n{detailed}",
            f"overall_soundscape:\n{soundscape_line}",
            f"non_diegetic_music:\n{intent.music_intent}",
        )
        text = "\n\n".join(sections)
        occurrences = validate_dialogue_occurrences(text, spec)

    section_map = dict(item.split(":\n", 1) for item in sections)
    dialogue_bytes = "\n".join(turn.text for turn in ordered).encode("utf-8")
    active_slots = tuple(
        binding.audio_slot_index
        for binding in spec.bindings
        if binding.speaker_key in active
    )
    return H3ExecutionPromptResult(
        prompt_profile=prompt_profile,
        text=text.strip(),
        sha256=hashlib.sha256(text.strip().encode("utf-8")).hexdigest(),
        mode=mode,
        sections=section_map,
        active_speakers=tuple(dict.fromkeys(turn.speaker_key for turn in ordered)),
        active_audio_slots=active_slots,
        dialogue_occurrences=occurrences,
        dialogue_sha256=hashlib.sha256(dialogue_bytes).hexdigest(),
        sampled_duration_sec=sampled_duration_sec,
        trimmed_context_sec=trimmed_context_sec,
        effective_new_footage_sec=effective_new_footage_sec,
    )


_V2_CONTROL_PLANE_TOKENS = (
    "Dramatic objective:",
    "Shot purpose:",
    "Director guidance:",
    "Preserve the authorized",
    "Current authority:",
    "canonical continuity evidence",
    "authorized dialogue",
    "no additional intelligible dialogue",
    "production contract",
    "planning authority",
)
_V2_DIALOGUE_RANGE_WINDOW_RE = re.compile(r"\d+(?:\.\d+)?s\s*-\s*\d+(?:\.\d+)?s")


def v2_prompt_hygiene_evidence(text: str) -> dict[str, str]:
    """H3 MODEL-FACING PROMPT ARCHITECTURE HARDENING: deterministic V2
    content-hygiene evidence, defense-in-depth on top of V2's positive
    typed serialization (the primary mechanism -- these backend-only
    phrases and the numeric dialogue-duration-range pattern are checked
    here only to catch a future regression, not as the mechanism that
    keeps them out in the first place)."""
    found_tokens = [tok for tok in _V2_CONTROL_PLANE_TOKENS if tok.lower() in text.lower()]
    return {
        "BACKEND_CONTROL_PLANE_LANGUAGE": "ZERO" if not found_tokens else f"FOUND:{','.join(found_tokens)}",
        "MODEL_FACING_DIALOGUE_RANGE_WINDOWS": (
            "ZERO" if not _V2_DIALOGUE_RANGE_WINDOW_RE.search(text) else "FOUND"
        ),
        "EXECUTION_TIMELINE_BLOCK": "ABSENT" if "Execution timeline:" not in text else "PRESENT",
    }


__all__ = [
    "H3_OFFICIAL_CLEAN_REF2VA_V1",
    "H3_OFFICIAL_NATIVE_REF2VA_V2",
    "ContinuationEndingStateConflict",
    "H3ExecutionPromptResult",
    "H3PromptCompilationError",
    "ResolvedExecutionIntent",
    "build_h3_speaker_token_map",
    "project_h3_execution_prompt",
    "resolve_continuation_boundary",
    "resolve_execution_intent",
    "resolve_target_participation",
    "v2_prompt_hygiene_evidence",
    "validate_dialogue_occurrences",
    "validate_resolved_execution_intent",
    "validate_silent_h3_execution_prompt",
]
