from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from h3_studio.domain.enums import ReferenceSlotKind, SpeechDeliveryIntent, SpeechRate
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
)
from h3_studio.production.speech_contract import DialogueBoundaryHint
from h3_studio.production.speech_delivery import delivery_intent_prose, speech_rate_prose
from h3_studio.workflows.injector import ReferenceInjection


class SpeakerBindingError(ValueError):
    """Raised when speaker/reference routing is ambiguous or invalid."""


# LF2-R4T-F14-B2: `speaker_key` (Speaker.key -- reference/voice-routing
# identity, e.g. "s1"/"s2" in real production) and `entity_key`/
# `character_label` (Entity.key -- the real Character/Story identity, e.g.
# "luca"/"alberto") are two DIFFERENT, independently-assigned backend
# namespaces that happen to live on the same SpeakerBinding record. Root
# cause traced in docs/LF2-R4T-F14-B2-ACCEPTANCE-REPORT.md: canonical
# narrative state (StoryLedgerEntry.CharacterStateLedger.entity_key) was
# previously keyed by speaker_key, so it silently used the wrong namespace.
# Local, model-facing labels such as "<Subject N>"/"(SN)"/"s1" must also
# never become canonical identity on their own -- they are resolved here
# via subject_index, which is assigned once from locked reference authority
# (never from screen position, left/right order, or render composition).
_LOCAL_SUBJECT_LABEL_RE = re.compile(r"^\(?s(?:ubject)?[\s_-]?(\d+)\)?$", re.IGNORECASE)


class SpeakerBinding(BaseModel):
    """
    Stable mapping between one visual Subject, logical Speaker ID,
    and that character's physical voice reference.

    Screen position is intentionally NOT part of this stable binding.
    A character may move, cross the frame, or exchange left/right
    positions without changing Subject, Speaker, voice, body, or mouth
    identity.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    speaker_key: str = Field(min_length=1)
    subject_index: int = Field(ge=1)
    character_label: str = Field(min_length=1)
    # These keys are backend provenance, not planner-selectable authority.
    # They make the Subject/Speaker/Entity chain auditable when display names
    # differ from stable database keys.
    subject_id: str | None = None
    subject_key: str | None = None
    entity_id: str | None = None
    entity_key: str | None = None
    speaker_id: str | None = None
    picture_slot_indexes: tuple[int, ...] = ()
    audio_slot_index: int = Field(ge=1)

    @field_validator(
        "speaker_key",
        "character_label",
    )
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = value.strip()

        if not stripped:
            raise ValueError("value must not be blank")

        return stripped

    @field_validator("picture_slot_indexes")
    @classmethod
    def validate_picture_slots(
        cls,
        value: tuple[int, ...],
    ) -> tuple[int, ...]:
        if any(index < 1 for index in value):
            raise ValueError("picture slot indexes must be positive")

        if len(value) != len(set(value)):
            raise ValueError("picture slot indexes must be unique")

        return value

    @property
    def subject_tag(self) -> str:
        return f"<Subject {self.subject_index}>"

    @property
    def picture_tags(self) -> tuple[str, ...]:
        return tuple(f"<Picture {index}>" for index in self.picture_slot_indexes)

    @property
    def primary_voice_slot(self) -> int:
        """Stable identity voice slot; it is not an active Clip audio slot."""
        return self.audio_slot_index


def canonical_character_identity(binding: SpeakerBinding) -> str:
    """The real Character/Entity identity for this binding.

    ``entity_key`` (Entity.key, the backend Reference-authority Character
    identity) takes precedence, then ``character_label``, then
    ``speaker_key`` only as a last resort when no Entity is linked at all --
    ``speaker_key`` is the Speaker.key voice/reference-ROUTING identity (a
    different namespace, e.g. "s1"/"s2" in real production) and must never
    be treated as canonical Character identity when a real entity_key is
    available. See the LF2-R4T-F14-B2 acceptance report for the traced root
    cause this fixes.
    """
    return binding.entity_key or binding.character_label or binding.speaker_key


def build_identity_resolution_map(
    bindings: Iterable[SpeakerBinding],
) -> tuple[dict[str, str], dict[int, str]]:
    """Map every raw identity string one of these bindings may legitimately
    carry (speaker_key, entity_key, character_label, subject_key --
    compared case-insensitively) to its ``canonical_character_identity``,
    plus a ``subject_index -> canonical`` table. Built entirely from
    persisted binding fields on locked reference authority -- never from
    position, screen order, or Clip-to-Clip ordering.
    """
    by_raw: dict[str, str] = {}
    by_index: dict[int, str] = {}
    for binding in bindings:
        canonical = canonical_character_identity(binding)
        for raw in (
            binding.speaker_key,
            binding.entity_key,
            binding.character_label,
            binding.subject_key,
        ):
            if raw:
                by_raw[str(raw).strip().casefold()] = canonical
        by_index[binding.subject_index] = canonical
    return by_raw, by_index


def resolve_character_identity(
    raw_key: str,
    by_raw: Mapping[str, str],
    by_index: Mapping[int, str],
) -> str | None:
    """Resolve one raw key -- a real speaker_key/entity_key/character_label,
    or a local model-facing subject label like "s1"/"S1"/"subject_2"/"(s3)"
    -- to its canonical Character identity, using ONLY the evidence in
    ``by_raw``/``by_index`` (see ``build_identity_resolution_map``). Returns
    ``None`` (never a guess) when nothing proves it -- the caller must treat
    that as unresolved, not silently keep the raw key as identity.
    """
    key_norm = str(raw_key).strip()
    resolved = by_raw.get(key_norm.casefold())
    if resolved is not None:
        return resolved
    match = _LOCAL_SUBJECT_LABEL_RE.match(key_norm)
    if match is None:
        return None
    return by_index.get(int(match.group(1)))


class DialogueTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    order: int = Field(ge=1)
    speaker_key: str = Field(min_length=1)
    text: str = Field(min_length=1)
    language: str = Field(default="English", min_length=1)
    delivery: tuple[str, ...] = ()
    speech_rate: SpeechRate | None = None
    delivery_intent: SpeechDeliveryIntent | None = None
    subtext: str | None = None
    performance_intent: str = Field(default="", max_length=300)
    listener_behavior: str = Field(default="", max_length=300)
    relationship_delta_target: str = Field(default="", max_length=300)
    body_action: str = Field(default="", max_length=300)
    line_id: str | None = None
    utterance_state: Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"] = "COMPLETE"
    interrupts_turn_order: int | None = Field(default=None, ge=1)
    boundary_hint: DialogueBoundaryHint | None = None

    @field_validator(
        "speaker_key",
        "text",
        "language",
    )
    @classmethod
    def strip_turn_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped

    @field_validator("delivery")
    @classmethod
    def strip_delivery(
        cls,
        value: tuple[str, ...],
    ) -> tuple[str, ...]:
        result = tuple(item.strip() for item in value if item.strip())

        if len(result) != len(set(result)):
            raise ValueError("delivery descriptors must be unique")

        return result

    _LEGACY_RATE_TAGS = frozenset({"fast", "quick", "slow", "quiet"})

    @model_validator(mode="after")
    def strip_conflicting_legacy_rate_tags(self) -> DialogueTurn:
        """Typed ``delivery_intent`` is the exclusive pace authority.

        Deterministically drop any legacy free-text ``delivery`` tag that
        would otherwise imply a conflicting pace (fast/quick/slow/quiet),
        so the model-facing prompt never carries contradictory delivery
        instructions. Non-rate tags (tone/emotion/volume/style) are
        preserved unchanged.
        """
        if (self.speech_rate is None and self.delivery_intent is None) or not self.delivery:
            return self
        filtered = tuple(
            item for item in self.delivery if item.casefold() not in self._LEGACY_RATE_TAGS
        )
        if filtered != self.delivery:
            object.__setattr__(self, "delivery", filtered)
        return self


class SpeakerPromptPlan(BaseModel):
    """
    Deterministic speaker-safe prompt input.

    This is intentionally not the future LLM ClipSpec. It is a small
    production stabilization contract used before Candidate generation.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    bindings: tuple[SpeakerBinding, ...] = Field(min_length=1)
    # Empty defaults to the full binding roster (see validate_binding_graph
    # below) -- additive/backward-compatible, mirrors ClipSpec.present_subject_keys.
    present_subject_keys: tuple[str, ...] = ()
    dialogue_turns: tuple[DialogueTurn, ...] = ()

    style: str = Field(min_length=1)
    continuity: str = Field(min_length=1)
    story_intent: str = Field(min_length=1)
    camera: str = Field(min_length=1)
    actions: str = Field(min_length=1)
    audio: str = Field(min_length=1)
    ending_state: str = Field(min_length=1)

    # Standalone audio that is intentionally NOT a character voice,
    # for example ambience/music. Character voice slots belong in
    # SpeakerBinding.audio_slot_index instead.
    auxiliary_audio_slots: tuple[int, ...] = ()

    # Paired video-audio can silently add speech/timbre conditioning.
    # It must therefore be explicitly opted into for speaker-safe clips.
    allowed_video_audio_slots: tuple[int, ...] = ()
    # Production composition sets this after resolving the locked preset.
    # Direct formatter callers may leave it false for legacy/unit fixtures.
    picture_authority_required: bool = False

    @field_validator(
        "style",
        "continuity",
        "story_intent",
        "camera",
        "actions",
        "audio",
        "ending_state",
    )
    @classmethod
    def strip_prompt_section(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("prompt section must not be blank")
        return stripped

    @field_validator(
        "auxiliary_audio_slots",
        "allowed_video_audio_slots",
    )
    @classmethod
    def validate_optional_slots(
        cls,
        value: tuple[int, ...],
    ) -> tuple[int, ...]:
        if any(index < 1 for index in value):
            raise ValueError("reference slot indexes must be positive")

        if len(value) != len(set(value)):
            raise ValueError("reference slot indexes must be unique")

        return value

    @model_validator(mode="after")
    def validate_binding_graph(
        self,
    ) -> SpeakerPromptPlan:
        speaker_keys = [item.speaker_key for item in self.bindings]
        subject_indexes = [item.subject_index for item in self.bindings]
        audio_slots = [item.audio_slot_index for item in self.bindings]

        if len(speaker_keys) != len(set(speaker_keys)):
            raise ValueError("speaker keys must be unique")

        if len(subject_indexes) != len(set(subject_indexes)):
            raise ValueError("subject indexes must be unique")

        if len(audio_slots) != len(set(audio_slots)):
            raise ValueError("character audio slots must be unique")

        if set(audio_slots).intersection(self.auxiliary_audio_slots):
            raise ValueError("auxiliary audio slots cannot also be character voice slots")

        turn_orders = [item.order for item in self.dialogue_turns]

        if len(turn_orders) != len(set(turn_orders)):
            raise ValueError("dialogue turn order values must be unique")

        known_speakers = set(speaker_keys)

        unknown = {
            turn.speaker_key
            for turn in self.dialogue_turns
            if turn.speaker_key not in known_speakers
        }

        if unknown:
            joined = ", ".join(sorted(unknown))
            raise ValueError(f"dialogue uses unknown speaker(s): {joined}")

        if not self.present_subject_keys:
            object.__setattr__(self, "present_subject_keys", tuple(speaker_keys))
        else:
            unknown_present = set(self.present_subject_keys) - known_speakers
            if unknown_present:
                raise ValueError(
                    f"present_subject_keys references unbound speaker(s): {sorted(unknown_present)}"
                )

        return self

    @property
    def active_speaker_keys(self) -> tuple[str, ...]:
        result: list[str] = []

        for turn in sorted(
            self.dialogue_turns,
            key=lambda item: item.order,
        ):
            if turn.speaker_key not in result:
                result.append(turn.speaker_key)

        return tuple(result)

    @property
    def active_audio_slot_indexes(self) -> tuple[int, ...]:
        """Audio slots injected for this Clip, distinct from locked identity."""
        active = set(self.active_speaker_keys)
        return tuple(
            binding.audio_slot_index
            for binding in self.bindings
            if binding.speaker_key in active
        )


def select_speaker_aware_references(
    references: tuple[ReferenceInjection, ...],
    plan: SpeakerPromptPlan,
) -> tuple[ReferenceInjection, ...]:
    """
    Filter voice references according to actual speakers in the Clip.

    Visual references stay available for on-screen identity.

    Character AUDIO references:
    - active speaker: required and retained;
    - inactive speaker: removed;
    - unbound standalone audio: rejected unless explicitly marked
      auxiliary.

    VIDEO_AUDIO references can introduce voice/speech conditioning and
    therefore require explicit opt-in.
    """

    binding_by_audio_slot = {binding.audio_slot_index: binding for binding in plan.bindings}

    active_speakers = set(plan.active_speaker_keys)
    auxiliary_audio = set(plan.auxiliary_audio_slots)
    allowed_video_audio = set(plan.allowed_video_audio_slots)
    present_subjects = set(plan.present_subject_keys)

    selected: list[ReferenceInjection] = []

    for reference in references:
        if (
            reference.slot_kind in (ReferenceSlotKind.PICTURE, ReferenceSlotKind.VIDEO)
            and present_subjects
        ):
            # A bound-but-absent character's picture/video identity reference
            # must not be injected. References with no speaker_key (scenery,
            # props, unbound assets) are never filtered by presence.
            owner = reference.speaker_key
            if owner is None:
                owner = next(
                    (
                        binding.speaker_key
                        for binding in plan.bindings
                        if reference.slot_index in binding.picture_slot_indexes
                    ),
                    None,
                )
            if owner is not None and owner not in present_subjects:
                continue
        if reference.slot_kind is ReferenceSlotKind.AUDIO:
            binding = binding_by_audio_slot.get(reference.slot_index)

            # Preset-resolved injections carry the authoritative speaker
            # relationship. A voice reference belonging to an inactive
            # character is intentionally skipped for this Clip; it is not an
            # unbound or auxiliary audio input.
            if reference.speaker_key is not None:
                if binding is not None and binding.speaker_key != reference.speaker_key:
                    raise SpeakerBindingError(
                        "audio reference slot "
                        f"{reference.slot_index} conflicts with authoritative speaker "
                        f"{reference.speaker_key}"
                    )
                if reference.speaker_key in active_speakers:
                    if binding is None:
                        raise SpeakerBindingError(
                            f"active speaker audio binding is missing for {reference.speaker_key}"
                        )
                    selected.append(reference)
                continue

            if binding is not None:
                if binding.speaker_key in active_speakers:
                    selected.append(reference)
                continue

            if reference.is_auxiliary or reference.slot_index in auxiliary_audio:
                selected.append(reference)
                continue

            raise SpeakerBindingError(
                "standalone audio reference slot "
                f"{reference.slot_index} is not bound to a "
                "speaker and is not explicitly auxiliary"
            )

        if (
            reference.slot_kind is ReferenceSlotKind.VIDEO_AUDIO
            and reference.slot_index not in allowed_video_audio
        ):
            raise SpeakerBindingError(
                "paired video-audio reference slot "
                f"{reference.slot_index} requires "
                "explicit speaker-safe opt-in"
            )

        selected.append(reference)

    selected_audio_slots = {
        item.slot_index for item in selected if item.slot_kind is ReferenceSlotKind.AUDIO
    }

    missing_active_audio = [
        binding.speaker_key
        for binding in plan.bindings
        if (
            binding.speaker_key in active_speakers
            and binding.audio_slot_index not in selected_audio_slots
        )
    ]

    if missing_active_audio:
        raise SpeakerBindingError(
            "active speaker voice reference missing for: " + ", ".join(missing_active_audio)
        )

    return tuple(selected)


def resolve_effective_speaker_audio_tags(
    references: tuple[ReferenceInjection, ...],
    plan: SpeakerPromptPlan,
) -> dict[str, str]:
    """
    Resolve the effective runtime <Audio N> tag for each active speaker.

    ReferenceBinding/SpeakerBinding audio_slot_index is a stable
    physical workflow slot. MiniMax H3 prompt audio ordinals instead
    follow the actual reference presentation order.

    H3 presents:
    - reference images;
    - reference videos, with each active paired soundtrack consuming
      an Audio ordinal immediately before its Video;
    - standalone audio references in connected/request order.

    Therefore physical standalone audio slot 2 becomes <Audio 1>
    when it is the only active audio reference.
    """

    active_speakers = set(plan.active_speaker_keys)

    binding_by_audio_slot = {binding.audio_slot_index: binding for binding in plan.bindings}

    active_video_slots = [
        reference.slot_index
        for reference in references
        if reference.slot_kind is ReferenceSlotKind.VIDEO
    ]

    paired_video_audio_slots = {
        reference.slot_index
        for reference in references
        if (reference.slot_kind is ReferenceSlotKind.VIDEO_AUDIO)
    }

    audio_ordinal = sum(1 for slot in active_video_slots if slot in paired_video_audio_slots)

    result: dict[str, str] = {}

    for reference in references:
        if reference.slot_kind is not ReferenceSlotKind.AUDIO:
            continue

        audio_ordinal += 1

        binding = binding_by_audio_slot.get(reference.slot_index)

        if binding is not None and binding.speaker_key in active_speakers:
            result[binding.speaker_key] = f"<Audio {audio_ordinal}>"

    missing = sorted(active_speakers.difference(result))

    if missing:
        raise SpeakerBindingError(
            "could not resolve effective H3 audio tag for active speaker(s): " + ", ".join(missing)
        )

    return result


def _default_effective_audio_tags(
    plan: SpeakerPromptPlan,
) -> dict[str, str]:
    """
    Compact active character standalone audios for direct formatter use.

    Production Candidate composition uses the real selected runtime
    references through resolve_effective_speaker_audio_tags().
    """

    active_speakers = set(plan.active_speaker_keys)

    active_bindings = sorted(
        (binding for binding in plan.bindings if binding.speaker_key in active_speakers),
        key=lambda binding: binding.audio_slot_index,
    )

    return {
        binding.speaker_key: f"<Audio {ordinal}>"
        for ordinal, binding in enumerate(
            active_bindings,
            start=1,
        )
    }


def build_speaker_locked_prompt_blocks(
    plan: SpeakerPromptPlan,
    *,
    speaker_audio_tags: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """
    Generate structured, generic prompt blocks for production verification.
    """
    bindings = {item.speaker_key: item for item in plan.bindings}
    active_speakers = set(plan.active_speaker_keys)
    audio_tags = dict(
        speaker_audio_tags
        if speaker_audio_tags is not None
        else _default_effective_audio_tags(plan)
    )

    missing_audio_tags = sorted(active_speakers.difference(audio_tags))
    if missing_audio_tags:
        raise SpeakerBindingError(
            "speaker prompt has no effective audio tag for: " + ", ".join(missing_audio_tags)
        )

    present_subjects = set(plan.present_subject_keys)
    missing_picture_bindings = [
        binding.speaker_key
        for binding in plan.bindings
        if not binding.picture_tags and (not present_subjects or binding.speaker_key in present_subjects)
    ]
    if plan.picture_authority_required and missing_picture_bindings:
        raise SpeakerBindingError(
            "active Subject has no concrete Picture authority: "
            + ", ".join(missing_picture_bindings)
        )
    picture_labels = {
        binding.speaker_key: (", ".join(binding.picture_tags) or "<Picture unresolved>")
        for binding in plan.bindings
    }

    blocks: list[dict[str, str]] = []

    # 1. GLOBAL REFERENCE DEFINITIONS
    global_refs = []
    for binding in plan.bindings:
        for picture_tag in binding.picture_tags:
            global_refs.append(
                f"{picture_tag} = {binding.character_label}'s fixed visual identity."
            )
        if binding.speaker_key in active_speakers:
            global_refs.append(
                f"{audio_tags[binding.speaker_key]} = "
                f"{binding.character_label}'s fixed voice identity "
                "and voice-timbre reference."
            )
    blocks.append(
        {
            "key": "global_reference_definitions",
            "title": "GLOBAL REFERENCE DEFINITIONS",
            "content": "\n".join(global_refs).rstrip(),
        }
    )

    # 2. SUBJECT DEFINITIONS
    subject_lines = []
    for binding in plan.bindings:
        subject_lines.append(
            f"{binding.subject_tag} is "
            f"{binding.character_label}, identified by "
            f"{picture_labels[binding.speaker_key]}."
        )
    blocks.append(
        {
            "key": "subject_definitions",
            "title": "SUBJECT DEFINITIONS",
            "content": "\n".join(subject_lines).rstrip(),
        }
    )

    # 3. ABSOLUTE SUBJECT-SPEAKER-AUDIO-BODY-MOUTH BINDING
    binding_lines: list[str] = []
    for binding in plan.bindings:
        binding_lines.extend(
            (
                binding.subject_tag,
                f"= {binding.character_label}",
                f"= {binding.speaker_key}",
            )
        )
        if binding.speaker_key in active_speakers:
            binding_lines.append(f"= {audio_tags[binding.speaker_key]}")
        else:
            binding_lines.append("= no active character voice reference in this clip")
        binding_lines.extend(
            (
                (
                    f"= the physical body belonging to "
                    f"{binding.character_label}, identified by "
                    f"{picture_labels[binding.speaker_key]}"
                ),
                "= the physical mouth on that SAME character body.",
                "",
            )
        )
    blocks.append(
        {
            "key": "absolute_subject_speaker_audio_body_mouth_binding",
            "title": "ABSOLUTE SUBJECT-SPEAKER-AUDIO-BODY-MOUTH BINDING",
            "content": "\n".join(binding_lines).rstrip(),
        }
    )

    # 4. VOICE IDENTITY LOCK
    voice_lines = [
        "Voice identity and emotional delivery are separate concepts.",
    ]
    for binding in plan.bindings:
        if binding.speaker_key not in active_speakers:
            continue
        voice_lines.extend(
            (
                (
                    f"Whenever {binding.speaker_key} speaks, "
                    f"{binding.subject_tag} / "
                    f"{binding.character_label} uses ONLY "
                    f"the fixed voice identity from "
                    f"{audio_tags[binding.speaker_key]}."
                ),
                (
                    "Emotional delivery may change, but the "
                    "speaker's base vocal timbre, vocal age, "
                    "resonance, pitch identity and characteristic "
                    "articulation remain stable."
                ),
                "",
            )
        )
    if not plan.dialogue_turns:
        voice_lines.extend(
            (
                "No active character voice reference is selected for this silent Clip.",
                "Preserve stored character identity authority for future dialogue Clips.",
            )
        )
    blocks.append(
        {
            "key": "voice_identity_lock",
            "title": "VOICE IDENTITY LOCK",
            "content": "\n".join(voice_lines).rstrip(),
        }
    )

    # 5. VISUAL IDENTITY AND PHYSICAL SPEAKER LOCK
    identity_lines = [
        "Subject identity follows the character's visual identity, NOT screen coordinates.",
        (
            "Characters may move, cross paths, change sides, "
            "or exchange left/right positions as required "
            "by the scene."
        ),
        (
            "Screen position never changes Subject identity, "
            "Speaker ID, voice identity, body identity, "
            "or physical mouth identity."
        ),
        "",
    ]
    for binding in plan.bindings:
        identity_lines.extend(
            (
                f"{binding.subject_tag} = {binding.character_label}",
                f"visual identity = {picture_labels[binding.speaker_key]}",
                "physical body = the body that preserves that same visual identity",
                "physical mouth = the mouth on that same character body",
                "",
            )
        )
    if plan.dialogue_turns:
        identity_lines.extend(
            (
                (
                    "For every spoken line, the active Subject is "
                    "the ONLY character whose physical mouth may "
                    "articulate that line."
                ),
                "",
                "All inactive on-screen characters remain vocally silent.",
                "Inactive listener lips remain CLOSED.",
                "Inactive listener jaws do NOT form speech syllables.",
                "Inactive listener mouths do NOT articulate the active dialogue.",
                "Listeners may move and react visually without becoming the speaker.",
            )
        )
    else:
        identity_lines.extend(
            (
                "This is a silent visual performance with relaxed closed mouths throughout.",
                "All Subjects keep relaxed closed mouths throughout the Clip.",
                "Use only the described physical action and selected environmental ambience.",
            )
        )
    blocks.append(
        {
            "key": "visual_identity_and_physical_speaker_lock",
            "title": "VISUAL IDENTITY AND PHYSICAL SPEAKER LOCK",
            "content": "\n".join(identity_lines).rstrip(),
        }
    )

    # 6. SPEAKER HANDOFF PROTOCOL.  A silent clip intentionally does not
    # receive this speech-oriented prompt surface; even negated speech terms
    # can prime a video model to vocalize.
    blocks.append(
        {
            "key": "speaker_handoff_protocol",
            "title": "SPEAKER HANDOFF PROTOCOL",
            "content": """At every change of speaker:
the current speaker finishes the complete line,
the current speaker's own mouth closes,
all mouths remain briefly closed during a silent handoff,
the next Subject becomes the only active speaker,
and only that Subject's own physical mouth begins articulation.

Movement or screen-position changes during the handoff do NOT
change character, speaker, voice, or mouth identity.

Do NOT overlap unintended speech articulation.""",
        }
    )

    if not plan.dialogue_turns:
        # Do not expose a speech-oriented protocol to H3 for a silent clip.
        # Even negated speech instructions can become a generative cue.
        blocks[-1]["content"] = (
            "SILENT BRIDGE — no active speaker, dialogue turn, or intentional vocal event.\n"
            "No character vocalization is part of this Clip."
        )

    # 7. STYLE
    blocks.append({"key": "style", "title": "STYLE", "content": plan.style})

    # 8. CONTINUITY
    continuity_content = plan.continuity
    if continuity_content and "no prior clips" not in continuity_content.casefold() and "opening shot" not in continuity_content.casefold():
        continuity_content = (
            f"{continuity_content}\n\n"
            "SEAMLESS CONTINUATION CONTRACT:\n"
            "BEGIN FROM THE EXACT APPROVED ENDING STATE OF THE PREVIOUS CLIP.\n"
            "Preserve until naturally changed:\n"
            "time of day, lighting, environment, character orientation, character position, pose, wardrobe, held props, camera axis, motion direction, speaker state.\n"
            "Do NOT restart or re-establish the scene.\n"
            "Do NOT reset character to a static standing pose if previous clip ended in motion.\n"
            "No unexplained teleport. No unexplained camera reset. No unexplained time-of-day change."
        )
    blocks.append({"key": "continuity", "title": "CONTINUITY", "content": continuity_content})

    # 9. STORY INTENT
    blocks.append({"key": "story_intent", "title": "STORY INTENT", "content": plan.story_intent})

    # 10. CAMERA
    blocks.append({"key": "camera", "title": "CAMERA", "content": plan.camera})

    # 11. ACTION / DIALOGUE TIMELINE
    timeline = [plan.actions]
    previous_speaker = None
    for turn in sorted(plan.dialogue_turns, key=lambda item: item.order):
        binding = bindings[turn.speaker_key]
        if previous_speaker is not None and previous_speaker != turn.speaker_key:
            previous = bindings[previous_speaker]
            timeline.extend(
                (
                    "",
                    "SPEAKER HANDOFF:",
                    (
                        f"{previous.subject_tag} / "
                        f"{previous.character_label} / "
                        f"{previous.speaker_key} finishes "
                        "the previous line completely."
                    ),
                    f"{previous.character_label}'s own physical mouth closes completely.",
                    "All on-screen mouths remain briefly closed in silence.",
                    (
                        f"{binding.subject_tag} / "
                        f"{binding.character_label} / "
                        f"{binding.speaker_key} now becomes "
                        "the only active speaker."
                    ),
                )
            )
        timeline.extend(
            (
                "",
                f"TURN {turn.order} — ACTIVE SPEAKER:",
                binding.subject_tag,
                binding.character_label,
                binding.speaker_key,
                audio_tags[binding.speaker_key],
                f"VISUAL IDENTITY: {picture_labels[binding.speaker_key]}",
                "",
                f"{binding.subject_tag} ({binding.speaker_key}) physically speaks on-screen:",
                "",
                f"<d>[{turn.language}] {turn.text}</d>",
                "",
                (
                    "ONLY the physical mouth belonging to "
                    f"{binding.subject_tag} / "
                    f"{binding.character_label} articulates "
                    "this line, wherever that character is "
                    "positioned in the frame."
                ),
                "Screen position does NOT determine speaker identity.",
            )
        )
        if turn.speech_rate is not None:
            timeline.extend(
                (
                    "",
                    "Speech rate only:",
                    speech_rate_prose(turn.speech_rate),
                    "Speech rate does NOT change the fixed speaker/voice identity.",
                )
            )
        elif turn.delivery_intent is not None:
            timeline.extend(
                (
                    "",
                    "Delivery only:",
                    delivery_intent_prose(turn.delivery_intent),
                    "Delivery does NOT change the fixed speaker/voice identity.",
                )
            )
        elif turn.delivery:
            timeline.extend(
                (
                    "",
                    "Delivery only:",
                    ", ".join(turn.delivery),
                    "Delivery does NOT change the fixed speaker/voice identity.",
                )
            )
        listeners = [item for item in plan.bindings if (item.speaker_key != turn.speaker_key)]
        if listeners:
            timeline.extend(("", "INACTIVE LISTENERS:"))
        for listener in listeners:
            timeline.extend(
                (
                    (
                        f"{listener.subject_tag} / "
                        f"{listener.character_label} / "
                        f"{listener.speaker_key} remains "
                        "completely silent."
                    ),
                    (
                        f"{listener.subject_tag} keeps the "
                        "visual identity from "
                        f"{picture_labels[listener.speaker_key]}, "
                        "regardless of current screen position."
                    ),
                    f"{listener.character_label}'s own lips remain CLOSED.",
                    f"{listener.character_label}'s own jaw does NOT articulate speech.",
                    f"{listener.character_label}'s own mouth does NOT form syllables.",
                    f"{listener.character_label} may move or react visually only.",
                )
            )
        previous_speaker = turn.speaker_key

    if not plan.dialogue_turns:
        timeline.extend(
            (
                "",
                "SILENT ACTION STATE:",
                "No active speaker is selected for this Clip.",
                "Characters perform the described physical action silently with relaxed closed mouths.",
                "Use environmental ambience only; do not introduce a character vocal event.",
            )
        )
    blocks.append(
        {
            "key": "action_dialogue_timeline",
            "title": "ACTION / DIALOGUE TIMELINE",
            "content": "\n".join(timeline).rstrip(),
        }
    )

    # 12. AUDIO
    blocks.append({"key": "audio", "title": "AUDIO", "content": plan.audio})

    # 13. IMPORTANT CONSTRAINTS
    constraints = """Subject identity, Speaker ID, voice identity, physical body and
physical mouth assignment are locked and MUST NOT be swapped.

Characters may move, cross, or exchange screen positions as required
by the scene.

Do NOT use screen position to redefine Subject identity.
Do NOT swap Subject identities between physical bodies.
Do NOT transfer one character's voice to another character's mouth.
Do NOT blend character voice references.
Do NOT make an inactive listener articulate another speaker's line.
Do NOT allow unintended simultaneous mouth articulation."""
    if not plan.dialogue_turns:
        constraints = """Subject visual identity and physical body assignment are locked.
Characters may move or exchange screen positions without changing identity.
This Clip uses SILENT audio execution: keep every mouth relaxed and closed.
Use environmental ambience and foley only."""
    blocks.append(
        {
            "key": "important_constraints",
            "title": "IMPORTANT CONSTRAINTS",
            "content": constraints,
        }
    )

    # 14. ENDING STATE
    blocks.append({"key": "ending_state", "title": "ENDING STATE", "content": plan.ending_state})

    if not plan.dialogue_turns:
        silent_content = {
            "voice_identity_lock": "No active character voice is selected for this silent Clip.",
            "visual_identity_and_physical_speaker_lock": (
                "Subject identity follows the concrete Picture reference, never screen position. "
                "All characters retain their assigned visual bodies and perform only the described silent action."
            ),
            "important_constraints": (
                "Preserve each Subject's concrete Picture identity and physical body. "
                "Keep mouths relaxed and closed during the silent action. "
                "Use only the selected environmental ambience."
            ),
        }
        for block in blocks:
            replacement = silent_content.get(block["key"])
            if replacement is not None:
                block["content"] = replacement

    return blocks


def format_speaker_locked_prompt(
    plan: SpeakerPromptPlan,
    *,
    speaker_audio_tags: Mapping[str, str] | None = None,
) -> str:
    """
    Generate deterministic Subject/Speaker/Audio/Body/Mouth locking.
    """
    blocks = build_speaker_locked_prompt_blocks(plan, speaker_audio_tags=speaker_audio_tags)
    formatted = []
    for b in blocks:
        formatted.append(f"{b['title']}:\n\n{b['content']}")
    return "\n\n\n".join(formatted).strip()


def build_speaker_safe_generation_request(
    base_request: CandidateGenerationRequest,
    plan: SpeakerPromptPlan,
) -> CandidateGenerationRequest:
    """
    Compose speaker-safe prompt/reference inputs and then hand control
    back to the existing Candidate generation pipeline.
    """

    references = select_speaker_aware_references(
        base_request.references,
        plan,
    )

    speaker_audio_tags = resolve_effective_speaker_audio_tags(
        references,
        plan,
    )

    prompt = format_speaker_locked_prompt(
        plan,
        speaker_audio_tags=speaker_audio_tags,
    )

    return replace(
        base_request,
        prompt=prompt,
        references=references,
    )
