from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from h3_studio.domain.enums import (
    SceneTransitionMode,
    SpeechDeliveryIntent,
    SpeechRate,
    TransitionAuthorityProvenance,
)
from h3_studio.production.dialogue_arc import LLMDialogueArcProposal
from h3_studio.production.director import (
    SceneDirectorPlan,
    ShotIntent,
    SpatialBeatIntent,
    SpatialBlockingIntent,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import DialogueBoundaryHint, SpeechContract
from h3_studio.story.schemas import ConfirmedMemoryDeltaInput, CreativeDirectorContext


class StoryPacket(BaseModel):
    """LLM proposal for one planning context; it contains no executable fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    episode_title: str = Field(min_length=1)
    clip_index: int = Field(default=1, ge=1)
    episode: dict[str, Any] = Field(default_factory=dict)
    current_act: dict[str, Any] | None = None
    current_scene: dict[str, Any] | None = None
    current_beat: dict[str, Any] | None = None
    act_title: str = Field(min_length=1)
    scene_title: str = Field(min_length=1)
    beat_title: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    conflict: str = Field(min_length=1)
    entry_state: dict[str, Any] = Field(default_factory=dict)
    required_change: str = Field(min_length=1)
    exit_state: dict[str, Any] = Field(default_factory=dict)
    canonical_history: tuple[dict[str, Any], ...] = ()
    recent_accepted_clips: tuple[dict[str, Any], ...] = ()
    # PR-3A: bounded, deterministic excerpts of approved evidence from Clips
    # older than recent_accepted_clips, retrieved only when an
    # UnresolvedThread names specific related_entity_keys (see
    # story/historical_evidence.py). Never a history dump; never
    # authoritative over story_memory's current reducer-produced state --
    # additive historical detail only.
    older_approved_evidence: tuple[dict[str, Any], ...] = ()
    previous_actual_ending_state: dict[str, Any] = Field(default_factory=dict)
    # F9 Section 17: normalized Character/Relationship/Prop/SceneTemporal
    # ledgers from the most recently approved Clip's StoryLedgerEntry.
    # Relationship/prop state has no other source in the packet — only
    # approved, human-confirmed evidence reaches here (never an LLM
    # proposal).
    story_state_ledgers: dict[str, Any] = Field(default_factory=dict)
    creative_director_context: CreativeDirectorContext = Field(
        default_factory=CreativeDirectorContext
    )
    story_memory: dict[str, Any] = Field(default_factory=dict)
    episode_bible: dict[str, Any] = Field(default_factory=dict)
    valid_speakers: tuple[str, ...] = ()
    authored_dialogue_lines: tuple[dict[str, Any], ...] = ()
    production_constraints: dict[str, Any] = Field(default_factory=dict)
    reference_preset_summary: str | None = None
    workflow_role: str | None = None
    creative_context_provenance: dict[str, str] = Field(default_factory=dict)
    progress: dict[str, Any] = Field(default_factory=dict)
    beat_progress: dict[str, Any] = Field(default_factory=dict)
    pacing: dict[str, Any] = Field(default_factory=dict)
    beat_execution_plan: dict[str, Any] = Field(default_factory=dict)
    clip_planning_envelope: dict[str, Any] = Field(default_factory=dict)
    episode_runtime_plan: dict[str, Any] = Field(default_factory=dict)
    current_temporal_authority: dict[str, Any] = Field(default_factory=dict)
    # Backend-resolved execution transition derived from StoryPacket state.
    # Workflow selection consumes this value; neither Composer nor workflow
    # code infers a scene boundary from prose.
    scene_transition_authority: SceneTransitionMode | None = None
    scene_transition_provenance: TransitionAuthorityProvenance | None = None
    future_lighting_arc: dict[str, Any] = Field(default_factory=dict)
    speech_production_envelope: dict[str, Any] = Field(default_factory=dict)
    authority_manifest: dict[str, Any] = Field(default_factory=dict)
    # Typed projections are serialized as dictionaries for compatibility with
    # immutable historical packets.  Their shape is validated at construction
    # by the story packet builder and exposed here for inspectors.
    story_authority: dict[str, Any] = Field(default_factory=dict)
    speech_requirement: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "episode_title",
        "act_title",
        "scene_title",
        "beat_title",
        "goal",
        "conflict",
        "required_change",
    )
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("text must not be blank")
        return value

    @model_validator(mode="after")
    def require_meaningful_change(self) -> StoryPacket:
        if self.entry_state and self.exit_state and self.entry_state == self.exit_state:
            raise ValueError("entry_state and exit_state must differ for a meaningful Beat change")
        return self


class PlannedEndingState(BaseModel):
    """Structured, backend-verifiable ending evidence planned before render."""

    model_config = ConfigDict(extra="allow", frozen=True)

    description: str = Field(min_length=1)
    character_states: dict[str, Any] = Field(default_factory=dict)
    environment_state: dict[str, Any] = Field(default_factory=dict)
    camera_state: dict[str, Any] = Field(default_factory=dict)
    story_state: dict[str, Any] = Field(default_factory=dict)
    continuity_notes: str = ""
    speaker_boundary: dict[str, Any] = Field(default_factory=dict)


class CharacterBlocking(BaseModel):
    """Start / end screen position of one character."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    speaker_key: str = Field(min_length=1)
    start: Literal["left", "center", "right"]
    end: Literal["left", "center", "right"] | None = None


class ClipSpec(BaseModel):
    """Validated creative proposal consumed by PromptMaster, never by ComfyUI directly."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    purpose: str = Field(min_length=1)
    story_intent: str = Field(min_length=1)
    style: str = Field(min_length=1)
    continuity: str = Field(min_length=1)
    camera: str = Field(min_length=1)
    actions: str = Field(min_length=1)
    audio: str = Field(min_length=1)
    # F15-G Audio Authority: optional authorized NON-VOCAL music intent
    # (e.g. "gentle instrumental strings") for the H3 prompt's
    # non_diegetic_music: section. Semantic creative intent only -- never
    # a filesystem path/asset ID. None -> "N/A" (unchanged prior
    # behavior). Never speech/vocal content.
    music_intent: str | None = None
    ending_state: str = Field(min_length=1)
    planned_ending_state: PlannedEndingState | None = None
    bindings: tuple[SpeakerBinding, ...] = Field(min_length=1)
    # Which bound characters are actually present/visible in this Clip.
    # Empty means "not yet narrowed" and defaults to the full binding roster
    # (today's behavior, unchanged) via validate_present_subject_keys below --
    # this is an additive, backward-compatible field. Populating it from
    # planner authority (narrowing it below the full roster) is a follow-up;
    # this field only builds and proves the enforcement mechanism.
    present_subject_keys: tuple[str, ...] = ()
    dialogue_turns: tuple[DialogueTurn, ...] = ()
    # A vocal event is distinct from dialogue (for example a deliberate
    # laugh or cry).  The backend uses this field to classify silent clips;
    # the LLM cannot make a silent clip audible through prose alone.
    intentional_vocal_events: tuple[str, ...] = ()
    speech_contract: SpeechContract | None = None
    clip_mode: Literal["ACTION", "BRIDGE", "HOLD", "TRANSITION"] = "ACTION"
    first_speaker: str | None = None
    last_speaker: str | None = None
    silent_tail_seconds: float = Field(default=0, ge=0, le=5)
    silent_head_seconds: float = Field(default=0, ge=0, le=5)
    auxiliary_audio_slots: tuple[int, ...] = ()
    allowed_video_audio_slots: tuple[int, ...] = ()
    schema_version: str = "1.0"
    beat_events_advanced: tuple[str, ...] = ()
    emotional_goal: str | None = None
    relationship_change: str | None = None
    information_change: str | None = None
    subtext: str | None = None


    # Structured references to authored Beat events. The compiler maps these
    # IDs to immutable event titles before execution.
    beat_event_ids: tuple[str, ...] = ()
    # LF2-R4T-F15-D: the Planner's PROPOSED StoryMemory deltas for this Clip
    # -- creative DATA only, never canonical. Reuses ConfirmedMemoryDeltaInput
    # exactly (no parallel memory model): the same typed, evidence-shaped
    # union a human reviewer's confirmed_memory_deltas already accepts at
    # approval time. Persisted verbatim into Candidate.clip_spec_json for
    # review visibility; NEVER read by any canonical StoryMemory write path
    # itself -- only an explicit, separate CandidateApproveRequest.
    # confirmed_memory_deltas argument (unchanged mechanism) can promote any
    # of these to real StoryMemory. A rejected/rerolled Candidate's proposals
    # are simply never referenced again.
    proposed_memory_deltas: tuple[ConfirmedMemoryDeltaInput, ...] = ()
    scene_director_plan: SceneDirectorPlan | None = None
    shot_intent: ShotIntent | None = None
    spatial_blocking: tuple[SpatialBlockingIntent, ...] = Field(default=(), max_length=8)
    spatial_beats: tuple[SpatialBeatIntent, ...] = Field(default=(), max_length=24)
    # LF2-R4T-F13: scheduled_event_ids is the backend BeatExecutionSchedule's
    # own authority for this ordinal -- written by the compiler, never
    # authored by the LLM. When the schedule allows exactly one event (or
    # none), the LLM is never asked to "remember" it; the compiler fills it
    # in directly. progression_mode is likewise backend-derived (ADVANCE /
    # BRIDGE / EXIT), distinct from the LLM-authored `clip_mode` prose
    # framing above. See story/pacing_authority.py's current_progression_mode.
    scheduled_event_ids: tuple[str, ...] = ()
    progression_mode: Literal["ADVANCE", "BRIDGE", "EXIT"] = "ADVANCE"
    # r5-v3.1 optional authority; omitted from dumps when unset so existing hashes do not change.
    scene_id: str | None = Field(default=None, max_length=80, exclude_if=lambda v: v is None)
    blocking: tuple[CharacterBlocking, ...] | None = Field(default=None, max_length=8, exclude_if=lambda v: v is None)
    shot_plan: Literal["auto", "cut", "continuous_two_shot", "split"] | None = Field(default=None, exclude_if=lambda v: v is None)
    continuation_next_same_speaker: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    # H3-3c-2 cinematic camera language & cross-scene transition style (optional; omitted when None)
    shot_size: Literal[
        "wide", "medium_wide", "medium", "medium_close_up", "close_up", "over_the_shoulder"
    ] | None = Field(default=None, exclude_if=lambda v: v is None)
    camera_angle: Literal[
        "eye_level", "low_angle", "high_angle", "over_the_shoulder"
    ] | None = Field(default=None, exclude_if=lambda v: v is None)
    camera_movement: Literal[
        "static", "push_in", "pull_out", "pan_left", "pan_right",
        "tilt_up", "tilt_down", "orbit_left", "orbit_right", "tracking", "gentle_handheld",
    ] | None = Field(default=None, exclude_if=lambda v: v is None)
    transition_style: Literal["hard_cut", "fade_black", "dissolve"] | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def is_silent(self) -> bool:
        return not self.dialogue_turns and not self.intentional_vocal_events

    @field_validator(
        "purpose",
        "story_intent",
        "style",
        "continuity",
        "camera",
        "actions",
        "audio",
        "ending_state",
        "first_speaker",
        "last_speaker",
    )
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("text must not be blank")
        return value

    @model_validator(mode="after")
    def validate_present_subject_keys(self) -> ClipSpec:
        known = tuple(binding.speaker_key for binding in self.bindings)
        if not self.present_subject_keys:
            object.__setattr__(self, "present_subject_keys", known)
            return self
        unknown = set(self.present_subject_keys) - set(known)
        if unknown:
            raise ValueError(f"present_subject_keys references unbound speaker(s): {sorted(unknown)}")
        return self

    @model_validator(mode="after")
    def validate_speakers(self) -> ClipSpec:
        known = {binding.speaker_key for binding in self.bindings}
        turns = sorted(self.dialogue_turns, key=lambda turn: turn.order)
        active_speakers = {turn.speaker_key for turn in turns}
        absent_active = active_speakers - set(self.present_subject_keys)
        if absent_active:
            raise ValueError(
                f"active speaker(s) not in present_subject_keys: {sorted(absent_active)}"
            )
        if self.first_speaker is not None and self.first_speaker not in known:
            raise ValueError("first_speaker is not in bindings")
        if self.last_speaker is not None and self.last_speaker not in known:
            raise ValueError("last_speaker is not in bindings")
        if turns:
            if self.first_speaker is not None and self.first_speaker != turns[0].speaker_key:
                raise ValueError("first_speaker does not match dialogue")
            if self.last_speaker is not None and self.last_speaker != turns[-1].speaker_key:
                raise ValueError("last_speaker does not match dialogue")
            orders = {turn.order: turn for turn in turns}
            if len(orders) != len(turns):
                raise ValueError("dialogue turn orders must be unique")
            for turn in turns:
                target_order = turn.interrupts_turn_order
                if target_order is None:
                    continue
                target = orders.get(target_order)
                if target is None or target.order >= turn.order:
                    raise ValueError("DIALOGUE_INTERRUPTION_TARGET_INVALID")
                if target.speaker_key == turn.speaker_key:
                    raise ValueError("DIALOGUE_INTERRUPTION_SAME_SPEAKER")
                if target.utterance_state not in {"INTERRUPTED", "TRAILING_OFF"}:
                    raise ValueError("DIALOGUE_INTERRUPTION_TARGET_NOT_UNFINISHED")
        if not turns and (self.first_speaker is not None or self.last_speaker is not None):
            raise ValueError("silent clips cannot declare first or last speaker")
        return self


class LLMDialogueTurn(BaseModel):
    """Bounded creative dialogue proposal.

    ``speaker_key`` and ``line_id`` are selectors only.  The compiler resolves
    the executable speaker/audio binding and, when available, replaces text
    with the exact authored ``DialogueLine`` text.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    order: int = Field(ge=1)
    speaker_key: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=240)
    language: str = Field(default="English", min_length=1, max_length=40)
    delivery: tuple[str, ...] = Field(default=(), max_length=4)
    speech_rate: SpeechRate | None = Field(default=None)
    delivery_intent: SpeechDeliveryIntent | None = Field(default=None)
    subtext: str | None = Field(default=None, max_length=240)
    performance_intent: str = Field(default="", max_length=300)
    listener_behavior: str = Field(default="", max_length=300)
    relationship_delta_target: str = Field(default="", max_length=300)
    body_action: str = Field(default="", max_length=300)
    line_id: str | None = Field(default=None, max_length=160)
    utterance_state: Literal["COMPLETE", "INTERRUPTED", "TRAILING_OFF"] = "COMPLETE"
    interrupts_turn_order: int | None = Field(default=None, ge=1)
    boundary_hint: DialogueBoundaryHint | None = None


DialogueMode = Literal["NO_DIALOGUE", "ORDINARY_DIALOGUE", "MULTI_TURN_ARC"]


class LLMClipProposal(BaseModel):
    """Creative-only planner output.

    This schema is deliberately incapable of expressing a workflow, latent,
    reference slot, or canonical decision.  The production compiler adds
    those values from backend authority before a Candidate can be prepared.
    ``ClipSpec`` remains readable for old immutable snapshots during the
    additive migration period.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    purpose: str = Field(min_length=1, max_length=320)
    story_intent: str = Field(min_length=1, max_length=800)
    style: str = Field(min_length=1, max_length=1000)
    continuity: str = Field(min_length=1, max_length=1000)
    camera: str = Field(min_length=1, max_length=700)
    actions: str = Field(min_length=1, max_length=1400)
    audio: str = Field(min_length=1, max_length=900)
    music_intent: str | None = Field(default=None, max_length=300)
    ending_state: str = Field(min_length=1, max_length=700)
    planned_ending_state: PlannedEndingState | None = None
    dialogue_turns: tuple[LLMDialogueTurn, ...] = Field(default=(), max_length=6)
    intentional_vocal_events: tuple[str, ...] = Field(default=(), max_length=4)
    clip_mode: Literal["ACTION", "BRIDGE", "HOLD", "TRANSITION"] = "ACTION"
    silent_tail_seconds: float = Field(default=0, ge=0, le=5)
    silent_head_seconds: float = Field(default=0, ge=0, le=5)
    beat_events_advanced: tuple[str, ...] = ()
    beat_event_ids: tuple[str, ...] = ()
    # LF2-R4T-F13: only meaningful -- and only present in the dynamically
    # constructed request schema -- when the current scheduled unit legally
    # allows a real choice among more than one event. When the schedule
    # allows exactly one event (the common case) or none (a BRIDGE unit),
    # the backend fills scheduled_event_ids in directly and this field is
    # not requested of the model at all. See planning/schema_builder.py.
    proposed_realized_event_ids: tuple[str, ...] = Field(default=(), max_length=4)
    emotional_goal: str | None = Field(default=None, max_length=400)
    relationship_change: str | None = Field(default=None, max_length=400)
    information_change: str | None = Field(default=None, max_length=400)
    subtext: str | None = Field(default=None, max_length=400)
    # Which bound characters (by speaker_key) are visible/present in this
    # Clip. Must be a subset of the valid_speakers/bindings the planner was
    # given -- the compiler rejects an unknown key. Leave empty when presence
    # beyond the active dialogue speakers is unclear; the backend then
    # resolves it deterministically (see execution_contract.compile_llm_proposal)
    # rather than the model guessing.
    present_subject_keys: tuple[str, ...] = Field(default=(), max_length=8)
    # LF2-R4T-F15-D: optional Planner-proposed StoryMemory deltas for this
    # Clip -- see ClipSpec.proposed_memory_deltas for the full contract.
    # Creative suggestion only; never itself canonical, never auto-confirmed.
    proposed_memory_deltas: tuple[ConfirmedMemoryDeltaInput, ...] = Field(default=(), max_length=6)
    scene_director_plan: SceneDirectorPlan | None = None
    shot_intent: ShotIntent | None = None
    spatial_blocking: tuple[SpatialBlockingIntent, ...] = Field(default=(), max_length=8)
    # LF2-R4T-F14-D2: optional creative proposal for a coherent multi-turn,
    # multi-Clip dialogue exchange, planned once instead of Clip-by-Clip.
    # Backend-additive: absent on every existing proposal shape/persisted
    # snapshot (defaults to None), never required, never itself execution
    # authority -- see production/dialogue_arc.py::validate_dialogue_arc_structure
    # for the deterministic backend validation an arc must still pass before
    # materialization.
    dialogue_arc_proposal: LLMDialogueArcProposal | None = Field(
        default=None,
        description=(
            "Populated only when dialogue_mode is MULTI_TURN_ARC: the full "
            "planned multi-Clip exchange. Participants and every turn speaker "
            "use only stable available speaker_key values, and every turn "
            "speaker is included in participants. dialogue_turns must still "
            "contain only the current Clip-sized segment of this exchange; do "
            "not pack the future arc into one Clip. This is planned future "
            "creative data only and never controls Beat exit, canonical truth, "
            "speaker/reference binding, workflow, or runtime authority."
        ),
    )
    # LF2-R4T-F14-Q2: the required, structurally-enforced mode selector. Made
    # required at the JSON-schema level in schema_builder.py (mirroring the
    # dialogue_turns pattern) so a live real-model response can never rely on
    # optional-field presence/absence to signal which of the three creative
    # dialogue shapes it chose. Kept optional here at the Pydantic level only
    # so ClipSpec-era stored/legacy LLMClipProposal payloads that never had
    # this key can still validate -- see _infer_legacy_dialogue_mode, which
    # only fires when the key is genuinely ABSENT from the raw payload. A key
    # that is explicitly present with a null value is not legacy data (no
    # historical payload shape ever emitted this field at all) -- it is
    # invalid new-model output and _require_explicit_dialogue_mode below
    # rejects it.
    dialogue_mode: DialogueMode | None = Field(
        default=None,
        description=(
            "Required. NO_DIALOGUE: silent/action/reaction Clip, dialogue_turns "
            "must be []. ORDINARY_DIALOGUE: this Clip's spoken dialogue_turns, "
            "including one long single-speaker line -- backend speech-duration "
            "authority (not you) decides if it needs D1 continuation. "
            "MULTI_TURN_ARC: a genuine multi-speaker exchange whose turns are "
            "intended to span multiple Clips; dialogue_turns still carries this "
            "Clip's segment and dialogue_arc_proposal carries the full plan."
        ),
    )
    # Internal provenance only: never part of the JSON schema offered to the
    # model (see schema_builder.py, which never adds this key) and excluded
    # from model_dump() by default, so it never leaks into the compiled
    # ExecutableClipSpec payload. Distinguishes a live model response that
    # explicitly chose dialogue_mode from one where legacy back-compat
    # inference filled it in, so real-Qwen benchmark evidence never counts an
    # inferred value as a successful explicit mode selection.
    dialogue_mode_source: Literal["MODEL_EXPLICIT", "LEGACY_INFERRED"] = Field(
        default="MODEL_EXPLICIT", exclude=True
    )
    # Internal evidence only, same exclude=True treatment as
    # dialogue_mode_source. LF2-R4T-F14-Q2 diagnostic finding: a real live
    # response frequently declares a non-ARC dialogue_mode (its
    # dialogue_turns already fully carry the required content) while still
    # attaching a leftover dialogue_arc_proposal -- llama.cpp's per-request
    # JSON-schema constraint has no mechanism to conditionally forbid a
    # property based on another property's chosen enum value, so this
    # cannot be closed at the schema level without a discriminated union
    # (rejected in schema_builder.py -- unsupported by the current
    # llama.cpp grammar path). Dropping the stray proposal is provably
    # lossless: a non-ARC mode's authoritative spoken content is
    # dialogue_turns, which is already present and unaffected, and the arc
    # was never going to be read as authority (see
    # PlanningService._attach_dialogue_arc_plan_if_valid, gated on
    # dialogue_mode == MULTI_TURN_ARC). This field records that the repair
    # fired, so benchmark evidence never hides it as a clean first-pass
    # response.
    dialogue_arc_proposal_dropped: bool = Field(default=False, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def _infer_legacy_dialogue_mode(cls, data: Any) -> Any:
        if not isinstance(data, dict) or "dialogue_mode" in data:
            return data
        data = dict(data)
        if data.get("dialogue_arc_proposal"):
            data["dialogue_mode"] = "MULTI_TURN_ARC"
        elif data.get("dialogue_turns"):
            data["dialogue_mode"] = "ORDINARY_DIALOGUE"
        else:
            data["dialogue_mode"] = "NO_DIALOGUE"
        data["dialogue_mode_source"] = "LEGACY_INFERRED"
        return data

    @model_validator(mode="after")
    def _require_explicit_dialogue_mode(self) -> LLMClipProposal:
        if self.dialogue_mode is None:
            raise ValueError(
                "DIALOGUE_MODE_REQUIRED: dialogue_mode was explicitly null or "
                "missing on a payload that is not recognized legacy data"
            )
        if self.dialogue_mode == "NO_DIALOGUE":
            if self.dialogue_turns:
                raise ValueError(
                    "DIALOGUE_MODE_INCONSISTENT: NO_DIALOGUE requires empty "
                    "dialogue_turns"
                )
        elif self.dialogue_mode == "ORDINARY_DIALOGUE":
            if not self.dialogue_turns:
                raise ValueError(
                    "DIALOGUE_MODE_INCONSISTENT: ORDINARY_DIALOGUE requires "
                    "non-empty dialogue_turns"
                )
        elif self.dialogue_mode == "MULTI_TURN_ARC" and (
            not self.dialogue_turns or self.dialogue_arc_proposal is None
        ):
            raise ValueError(
                "DIALOGUE_MODE_INCONSISTENT: MULTI_TURN_ARC requires "
                "non-empty dialogue_turns (this Clip's segment) and a "
                "populated dialogue_arc_proposal"
            )
        # A stray dialogue_arc_proposal on a non-ARC mode is dropped, never
        # rejected: see dialogue_arc_proposal_dropped's docstring for why
        # this specific repair is provably lossless (dialogue_turns already
        # carries this mode's full authoritative content, and a non-ARC
        # proposal was never going to be read as Arc authority). This is the
        # ONLY silent reinterpretation this contract performs -- every other
        # inconsistent combination above is a hard reject into the existing
        # bounded repair/replan path.
        if self.dialogue_mode != "MULTI_TURN_ARC" and self.dialogue_arc_proposal is not None:
            return self.model_copy(
                update={"dialogue_arc_proposal": None, "dialogue_arc_proposal_dropped": True}
            )
        return self


PlanningReasonCode = Literal[
    "NO_SPEECH_NEEDED",
    "SINGLE_DIALOGUE_EXCHANGE",
    "LONG_SINGLE_SPEAKER",
    "MULTI_TURN_EXCHANGE",
    "RELATIONSHIP_DIALOGUE_PROGRESSION",
    "INFORMATION_DIALOGUE_PROGRESSION",
]


class DialogueModeDecision(BaseModel):
    """LF2-R4T-F14-Q2P Stage A output: a pure classification decision, never
    creative prose. ``planning_reason_code`` is a small closed enum (never
    free-text chain-of-thought) purely for diagnostics -- it carries no
    authority and is never persisted as model reasoning."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dialogue_mode: DialogueMode
    planning_reason_code: PlanningReasonCode | None = None


class ExecutableClipSpec(ClipSpec):
    """Compiler output with backend-derived execution authority attached."""

    proposal_sha256: str = Field(min_length=64, max_length=64)
    compiled_authority_hash: str = Field(min_length=64, max_length=64)
    compiler_version: str = "r4t-f7-v1"
    # Per-field source tagging so the UI/evidence trail can distinguish
    # LLM-authored content from backend-compiled/authoritative content
    # without guessing from field names alone. Keys are ClipSpec field
    # names; values are one of LLM_PROPOSAL/STORY_AUTHORITY/
    # REFERENCE_AUTHORITY/PACING_AUTHORITY/BACKEND_COMPILER. Additive --
    # absent for any field not explicitly tagged by the compiler.
    field_provenance: dict[str, str] = Field(default_factory=dict)


TargetParticipationRole = Literal[
    "ACTIVE_SPEAKER",
    "SILENT_LISTENER",
    "SILENT_ACTOR",
    "NONVERBAL_VOCAL_ACTOR",
]


class CharacterTargetParticipation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    character_label: str
    subject_index: int
    picture_slot_indexes: tuple[int, ...]
    role: TargetParticipationRole
    is_active_speaker: bool
    speaker_key: str
    target_local_speaker_token: str | None = None
    audio_slot_index: int | None = None
    authorized_dialogue_turns: tuple[int, ...] = ()
    physical_mouth_owner: bool = False


class ResolvedTargetParticipationPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = "r4t-f16-participation-v1"
    participations: tuple[CharacterTargetParticipation, ...]
    active_speaker_labels: tuple[str, ...]
    silent_listener_labels: tuple[str, ...]
    boundary_switch: bool = False
    previous_speaker_label: str | None = None
