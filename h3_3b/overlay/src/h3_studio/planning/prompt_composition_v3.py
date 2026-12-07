"""H3 HYBRID PROMPT COMPOSER V3 -- stochastic composition, split from
deterministic finalization.

Architecture (see /home/justin/.claude/plans/you-are-taking-over-zesty-lemon.md,
"H3 HYBRID PROMPT COMPOSER V3"):

    existing typed authority (ClipSpec/ResolvedExecutionIntent/director_prose_v2)
        -> PromptCompositionPacket (read-only projection, this module)
        -> PromptComposer (stochastic; LLMProvider-backed or a deterministic
           fake for tests)
        -> PromptDraft (structured; validated; frozen)
        -> deterministic H3 Finalizer (this module: finalize_prompt_draft)
        -> FINAL_H3_PROMPT

The Composer never sees exact dialogue lexical text (only non-lexical
metadata + a placeholder per authorized DialogueEvent -- see
``DialogueEventMeta``) and never sees backend control-plane state (DB
metadata, review evidence, Candidate/canonical paths, production-contract
prose). It may phrase already-authorized ActionBeats/ReactionBeats/camera
intent/ending state; it may never invent a new story-significant event --
callers that find insufficient typed coverage must signal
``PROMPT_COMPOSITION_REPLAN_REQUIRED`` at the planning layer, never let the
Composer improvise filler.

Finalization is a pure, deterministic function of a frozen ``PromptDraft``
plus the same typed authority the packet was projected from -- it never
regex-rewrites Composer prose (that antipattern, applied to V2's
``director_prose`` output, is exactly what produced the corrupted
fragments this milestone exists to fix). This determinism is what lets a
server-side re-finalization (T2-H0A's split verification, see
``production/contract.py``) prove prompt origin without re-invoking the
(stochastic) Composer.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from h3_studio.domain.enums import SceneTransitionMode
from h3_studio.production.director import ShotIntent, SpatialBlockingIntent
from h3_studio.production.speaker_binding import (
    _LOCAL_SUBJECT_LABEL_RE,
    build_identity_resolution_map,
    canonical_character_identity,
    resolve_character_identity,
)
from h3_studio.production.speech_delivery import delivery_intent_prose, speech_rate_prose

if TYPE_CHECKING:
    from h3_studio.planning.h3_execution_prompt import H3ExecutionPromptResult
    from h3_studio.planning.schemas import ClipSpec

# H3 MODEL-FACING PROMPT ARCHITECTURE HARDENING (2026-09): the timeline-first
# hybrid-composer production profile. Additive alongside H3_OFFICIAL_CLEAN_REF2VA_V1
# and H3_OFFICIAL_NATIVE_REF2VA_V2 (both untouched, still the default for every
# existing caller) -- V1/V2 provenance stays distinguishable, this profile is
# never silently made the global default. Selecting it routes a Candidate
# through THIS module's TemporalPerformancePlan -> PromptCompositionPacket ->
# PromptComposer -> frozen PromptDraft -> deterministic Finalizer pipeline
# instead of ``h3_execution_prompt.project_h3_execution_prompt``.
H3_TIMELINE_FIRST_HYBRID_REF2VA_V3 = "h3-timeline-first-hybrid-ref2va-v3"


class GlobalTemporalOrder:
    """Single backend-owned order protocol for heterogeneous temporal beats."""

    TURN_STRIDE = 100
    CLOSURE_OFFSET = 10
    REACTION_OFFSET = 20

    @classmethod
    def dialogue(cls, turn_order: int) -> int:
        return turn_order * cls.TURN_STRIDE

    @classmethod
    def closure(cls, turn_order: int) -> int:
        return cls.dialogue(turn_order) + cls.CLOSURE_OFFSET

    @classmethod
    def reaction(cls, turn_order: int) -> int:
        return cls.dialogue(turn_order) + cls.REACTION_OFFSET

    @classmethod
    def validate_spatial(cls, value: int, dialogue_orders: tuple[int, ...]) -> None:
        reserved = {
            item
            for turn in dialogue_orders
            for item in (cls.dialogue(turn), cls.closure(turn), cls.reaction(turn))
        }
        if value in reserved:
            raise ValueError("GLOBAL_TEMPORAL_ORDER_RESERVED_COLLISION")
        for turn in dialogue_orders:
            if cls.dialogue(turn) < value < cls.closure(turn):
                raise ValueError("DIALOGUE_CLOSURE_ADJACENCY_VIOLATION")

# --------------------------------------------------------------------------
# TemporalPerformancePlan -- backend-owned WHAT/WHEN authority, resolved
# from existing typed production authority (SpeechBeat/DialogueEvent/
# build_dialogue_timing_budget/ActionBeat/ReactionBeat/camera timing/
# ending state -- never a second timing authority or second planner). The
# Composer never sees this layer directly; it sees only the ordered beat
# projection exposed through PromptCompositionPacket.beats, and it may
# never reorder/merge/invent beats. Two distinct timelines: this plan's
# beats reference the exact-numeric BACKEND FEASIBILITY window (used for
# budget/replan decisions only) -- the MODEL-FACING performance prose
# generated later must express causal order ("At first... Then...
# Finally...") and must never reserialize that numeric window as a
# declared speaking-duration range (the confirmed V1/V2 DIALOGUE_EXTRA
# hypothesis: an oversized stated "speaker active" interval outlives the
# finite <d> event and invites H3 to fill the remainder with more speech).
# --------------------------------------------------------------------------

TemporalBeatKind = Literal[
    "OPENING_STATE",
    "PHYSICAL_ACTION",
    "DIALOGUE_EVENT",
    "ACTIVE_SPEAKER_CLOSURE",
    "LISTENER_REACTION",
    "SPEAKER_HANDOFF",
    "CAMERA_PROGRESS",
    "ENVIRONMENTAL_CONTINUATION",
    "SETTLE_HOLD",
    "ENDING_STATE",
]

TemporalBeatDuration = Literal["INSTANT", "TRANSITION", "SUSTAINED", "ENDING"]

# Scene-transition authority (plan directive Sec. 12-14): a typed decision,
# made by planning authority BEFORE composition, never inferred by the
# Composer from prose and never chosen by the workflow layer. Reuses the
# existing ``story.temporal.EnvironmentContinuityState`` comparison (the
# same real mechanism ``validate_same_scene_continuity`` already applies
# to V1/V2 prose, here made structural/typed instead of a post-hoc text
# scan) rather than inventing a parallel continuity concept.
_TIME_OF_DAY_OPPOSITES: dict[str, tuple[str, ...]] = {
    "night": ("day", "morning", "afternoon", "sunset", "golden hour"),
    "day": ("night", "midnight", "moonlit", "starlit"),
    "afternoon": ("night", "midnight", "moonlit", "starlit"),
    "golden hour": ("midnight", "night", "moonlit"),
    "sunset": ("morning", "midnight", "night"),
}


def resolve_scene_transition_mode(
    current_environment: Any,
    previous_ending_environment: Any | None,
    *,
    shot_cut_requested: bool = False,
) -> SceneTransitionMode:
    """Decide same-scene-continuation / same-scene-new-shot / new-scene-
    reestablish from real typed environment state -- both arguments are
    ``story.temporal.EnvironmentContinuityState`` (accepted as ``Any``
    here only to avoid a hard import cycle; callers pass the real type).
    ``previous_ending_environment=None`` (a START target, no predecessor)
    is always SAME_SCENE_CONTINUATION or SAME_SCENE_NEW_SHOT depending on
    ``shot_cut_requested`` -- there is no "previous scene" to diverge
    from. A material field conflict (location differs, or time_of_day/
    lighting_phase falls in the other's documented opposite set) is a
    real scene change; do not pretend incompatible previous state
    continues merely because a previous Clip exists."""
    if previous_ending_environment is not None:
        prev_location = getattr(previous_ending_environment, "location", None)
        cur_location = getattr(current_environment, "location", None)
        if prev_location and cur_location and prev_location.casefold() != cur_location.casefold():
            return SceneTransitionMode.NEW_SCENE_REESTABLISH
        for field in ("time_of_day", "lighting_phase"):
            prev_value = getattr(previous_ending_environment, field, None)
            cur_value = getattr(current_environment, field, None)
            if not prev_value or not cur_value:
                continue
            prev_key = prev_value.casefold()
            cur_key = cur_value.casefold()
            if cur_key in _TIME_OF_DAY_OPPOSITES.get(prev_key, ()):
                return SceneTransitionMode.NEW_SCENE_REESTABLISH
    return SceneTransitionMode.SAME_SCENE_NEW_SHOT if shot_cut_requested else SceneTransitionMode.SAME_SCENE_CONTINUATION


class TemporalBeat(BaseModel):
    """One ordered, typed unit of the performance timeline. Every beat
    MUST trace back to real existing typed authority via
    ``authority_source_type``/``authority_source_key`` (e.g.
    ``"DialogueEvent"``/``"turn_1"``, ``"ActionBeat"``/``"gesture_1"``) --
    a beat is never invented merely to fill time. ``duration_kind`` lets a
    beat represent a SUSTAINED state (holding a gaze, continuing to walk)
    rather than forcing an artificial one-beat-per-instant schedule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    beat_id: str = Field(min_length=1)
    order: int
    kind: TemporalBeatKind
    duration_kind: TemporalBeatDuration = "INSTANT"
    authority_source_type: str = Field(min_length=1)
    authority_source_key: str = Field(min_length=1)
    involved_character_keys: tuple[str, ...] = ()
    active_speaker_key: str | None = None
    dialogue_turn_order: int | None = None
    closure_for_turn_order: int | None = None
    # Non-lexical delivery metadata only.  Exact dialogue remains outside
    # the CompositionPacket and is injected solely by the Finalizer.
    speech_rate: str = ""
    feasibility_window_sec: tuple[float, float] | None = None
    description: str = Field(min_length=1)
    # Shot grammar (plan directive Sec. 10-11): defaults to shot_index=1
    # for every existing caller -- a single continuous shot, byte-identical
    # to pre-shot-transition behavior. A caller with real resolved camera
    # cut authority may assign shot_index=2/3/... to beats from a real cut
    # onward, with shot_cut_at_sec set on the FIRST beat of that new shot
    # only (validated below) -- never invented merely to vary the prompt.
    shot_index: int = Field(default=1, ge=1)
    shot_cut_at_sec: float | None = None
    # Dynamic staging is an ordered property of this Beat, never a character
    # identity key. subject_index remains a visual-reference selector only.
    spatial_blocking: tuple[SpatialBlockingIntent, ...] = ()
    spatial_owner_keys: tuple[str, ...] = ()

    @field_validator("beat_id")
    @classmethod
    def _beat_id_shape(cls, value: str) -> str:
        if not re.match(r"^[a-z][a-z0-9_]*$", value):
            raise ValueError("beat_id must be lower_snake_case")
        return value


class TemporalPerformancePlan(BaseModel):
    """Resolved orchestration layer over existing production timing
    authority -- NOT a replacement for ClipSpec/SpeechBeat/
    build_dialogue_timing_budget, a projection built from their outputs.
    Decides WHAT happens, in what order, and (via each beat's
    ``feasibility_window_sec``, sourced from the real backend timing
    authority) how the target duration is allocated. The Composer only
    ever sees the ordered ``kind``/``description``/character metadata --
    never the raw numeric feasibility window (that stays backend-only,
    per the two-timelines rule above)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["h3-temporal-performance-plan-v1"] = "h3-temporal-performance-plan-v1"
    target_duration_sec: float
    beats: tuple[TemporalBeat, ...] = Field(min_length=1)
    # Defaults to the pre-scene-transition-authority behavior (no
    # divergence ever detected) for every existing caller -- additive,
    # non-breaking. Real callers with previous-Clip continuity data set
    # this via resolve_scene_transition_mode().
    scene_transition_mode: SceneTransitionMode = SceneTransitionMode.SAME_SCENE_CONTINUATION
    story_intent: str = ""

    @model_validator(mode="after")
    def _order_dense_and_ascending(self) -> TemporalPerformancePlan:
        orders = [beat.order for beat in self.beats]
        if orders != sorted(orders) or len(set(orders)) != len(orders):
            raise ValueError("TemporalPerformancePlan beats must have unique, ascending order")
        return self

    @model_validator(mode="after")
    def _shot_sequence_valid(self) -> TemporalPerformancePlan:
        """Beats are already order-sorted (checked above). shot_index must
        never decrease, must start at 1, and a cut timestamp is required
        exactly on the first beat of a new (higher) shot_index -- never on
        a later beat of that same shot (one cut, one timestamp, one
        owner), never on shot 1 (it has no preceding cut), and never
        skipping a shot number."""
        seen_shot = 0
        prev_cut: float | None = None
        for beat in self.beats:
            if beat.shot_index < seen_shot:
                raise ValueError("TemporalPerformancePlan shot_index must not decrease")
            if beat.shot_index == seen_shot + 1 and seen_shot >= 1:
                if beat.shot_cut_at_sec is None:
                    raise ValueError(
                        f"beat {beat.beat_id} starts shot {beat.shot_index} without shot_cut_at_sec"
                    )
                if beat.shot_cut_at_sec <= (prev_cut or 0.0) and seen_shot > 1:
                    raise ValueError("later Shot timestamps must strictly increase")
                if not (0.0 < beat.shot_cut_at_sec < self.target_duration_sec):
                    raise ValueError("shot_cut_at_sec must fall within the target duration")
                prev_cut = beat.shot_cut_at_sec
                seen_shot = beat.shot_index
            elif beat.shot_index > seen_shot + 1:
                raise ValueError("TemporalPerformancePlan shot_index must not skip a shot number")
            elif beat.shot_index == seen_shot:
                if beat.shot_cut_at_sec is not None:
                    raise ValueError(
                        f"beat {beat.beat_id} is not the first beat of its shot; "
                        "shot_cut_at_sec belongs only on the shot's first beat"
                    )
            else:  # first beat overall, shot_index == 1
                if beat.shot_cut_at_sec is not None:
                    raise ValueError("shot 1 has no preceding cut; shot_cut_at_sec must be None")
                seen_shot = beat.shot_index
        return self

    def shot_count(self) -> int:
        return max((beat.shot_index for beat in self.beats), default=1)

    def canonical_bytes(self) -> bytes:
        """Deterministic serialization for hashing -- same discipline as
        PromptCompositionPacket.canonical_bytes: stable field/list
        ordering, no timestamps/UUIDs/unordered collections, and
        critically no Composer prose (this hash is computed BEFORE any
        Composer call and must never depend on its stochastic output)."""
        payload = self.model_dump(mode="json")
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
            "utf-8"
        )

    def canonical_sha256(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()

    def dialogue_beats_in_order(self) -> tuple[TemporalBeat, ...]:
        return tuple(b for b in self.beats if b.kind == "DIALOGUE_EVENT")


def validate_v3_production_temporal_plan(plan: TemporalPerformancePlan) -> None:
    """Non-optional V3 production gate; never selected by caller payload."""
    if not plan.beats or plan.beats[-1].kind != "ENDING_STATE":
        raise ValueError("TEMPORAL_ENDING_STATE_NOT_FINAL")
    if any(b.kind == "ENDING_STATE" for b in plan.beats[:-1]):
        raise ValueError("TEMPORAL_ENDING_STATE_NOT_FINAL")

    dialogue_beats = [b for b in plan.beats if b.kind == "DIALOGUE_EVENT"]
    closure_beats = [b for b in plan.beats if b.kind == "ACTIVE_SPEAKER_CLOSURE"]

    seen_closure_turns: set[int] = set()
    for c in closure_beats:
        if c.closure_for_turn_order is None:
            raise ValueError("ORPHAN_SPEAKER_CLOSURE")
        if c.closure_for_turn_order in seen_closure_turns:
            raise ValueError("DUPLICATE_SPEAKER_CLOSURE")
        seen_closure_turns.add(c.closure_for_turn_order)

    seen_dialogue_turns: set[int] = set()
    for d in dialogue_beats:
        if d.dialogue_turn_order is None:
            raise ValueError("DIALOGUE_TURN_ORDER_MISSING")
        if d.dialogue_turn_order in seen_dialogue_turns:
            raise ValueError("DUPLICATE_DIALOGUE_TURN")
        seen_dialogue_turns.add(d.dialogue_turn_order)

    for d_turn in seen_dialogue_turns:
        if d_turn not in seen_closure_turns:
            raise ValueError("DIALOGUE_CLOSURE_MISSING")

    for c_turn in seen_closure_turns:
        if c_turn not in seen_dialogue_turns:
            raise ValueError("ORPHAN_SPEAKER_CLOSURE")

    dialogue_seen_so_far: set[int] = set()
    for index, beat in enumerate(plan.beats):
        if beat.kind == "DIALOGUE_EVENT":
            assert beat.dialogue_turn_order is not None
            dialogue_seen_so_far.add(beat.dialogue_turn_order)
            if index + 1 >= len(plan.beats):
                raise ValueError("DIALOGUE_CLOSURE_MISSING")
            following = plan.beats[index + 1]
            if following.kind != "ACTIVE_SPEAKER_CLOSURE":
                raise ValueError("DIALOGUE_CLOSURE_ADJACENCY_VIOLATION")
            if following.closure_for_turn_order != beat.dialogue_turn_order:
                raise ValueError("DIALOGUE_CLOSURE_STRUCTURAL_MISMATCH")
        elif beat.kind == "ACTIVE_SPEAKER_CLOSURE":
            assert beat.closure_for_turn_order is not None
            if beat.closure_for_turn_order not in dialogue_seen_so_far:
                raise ValueError("CLOSURE_BEFORE_DIALOGUE")
            preceding = plan.beats[index - 1] if index > 0 else None
            if (
                preceding is None
                or preceding.kind != "DIALOGUE_EVENT"
                or preceding.dialogue_turn_order != beat.closure_for_turn_order
            ):
                raise ValueError("ORPHAN_SPEAKER_CLOSURE")

    dialogue_orders = tuple(
        d.dialogue_turn_order for d in dialogue_beats if d.dialogue_turn_order is not None
    )
    for beat in plan.beats:
        if beat.kind in ("PHYSICAL_ACTION", "CAMERA_PROGRESS"):
            GlobalTemporalOrder.validate_spatial(beat.order, dialogue_orders)



class TemporalCoverageResult(BaseModel):
    """Pre-composition gate result (plan directive Sec. 10-13): NOT a
    word-count or event-density test. A target has coherent coverage if
    every interval of its dramatic duration is accounted for by a
    beat -- an INSTANT beat OR a SUSTAINED_STATE beat extending coverage
    forward. Short dialogue is fine given real surrounding authorized
    coverage; short dialogue with nothing authorized afterward is not."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    covered: bool
    reason: Literal["TEMPORAL_EVENT_COVERAGE_OK", "INSUFFICIENT_TEMPORAL_EVENT_COVERAGE"]
    uncovered_intervals: tuple[tuple[float, float], ...] = ()


def evaluate_temporal_event_coverage(
    plan: TemporalPerformancePlan, *, max_gap_sec: float = 0.75
) -> TemporalCoverageResult:
    """Conservative coverage check: beats with a known
    ``feasibility_window_sec`` are merged (SUSTAINED beats are treated as
    extending coverage across their window) and any gap between merged
    windows -- or before the first / after the last -- wider than
    ``max_gap_sec`` is reported as uncovered. Beats without a known
    window (e.g. a purely descriptive CAMERA_PROGRESS beat with no
    numeric budget yet) are not used to close gaps, so under-specified
    plans fail closed rather than silently passing."""
    windows = sorted(
        (b.feasibility_window_sec for b in plan.beats if b.feasibility_window_sec is not None),
        key=lambda w: w[0],
    )
    gaps: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in windows:
        if start - cursor > max_gap_sec:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if plan.target_duration_sec - cursor > max_gap_sec:
        gaps.append((cursor, plan.target_duration_sec))
    if gaps:
        return TemporalCoverageResult(
            covered=False,
            reason="INSUFFICIENT_TEMPORAL_EVENT_COVERAGE",
            uncovered_intervals=tuple(gaps),
        )
    return TemporalCoverageResult(covered=True, reason="TEMPORAL_EVENT_COVERAGE_OK")


class TemporalPerformanceReplanRequired(RuntimeError):
    """Raised (never silently swallowed into Composer filler) when
    ``evaluate_temporal_event_coverage`` fails -- the planning layer must
    add/restructure ActionBeats/ReactionBeats/ending behavior BEFORE
    creative authority freezes; the Composer is never called to invent
    coverage."""

    def __init__(self, coverage: TemporalCoverageResult) -> None:
        super().__init__(coverage.reason)
        self.coverage = coverage


# --------------------------------------------------------------------------
# PromptCompositionPacket -- read-only projection, never a second planner.
# --------------------------------------------------------------------------

_PLACEHOLDER_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


class DialogueEventMeta(BaseModel):
    """Non-lexical metadata for one authorized DialogueEvent.

    Deliberately excludes the exact spoken words -- the Composer receives
    only this typed metadata plus ``placeholder``; the deterministic
    finalizer alone resolves the placeholder to the real
    ``<Subject N> ... <d>[Language] EXACT TEXT</d>`` event. This is a
    structural guarantee against lexical echo/paraphrase leaking into
    summary/detailed_description/soundscape prose, and (because a future
    turn's DialogueEventMeta is never included in a packet projected for
    an earlier turn) against future-dialogue leakage by construction.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    beat_id: str = Field(min_length=1)
    placeholder: str = Field(min_length=1)
    speaker_key: str = Field(min_length=1)
    order: int
    language: str = Field(min_length=1)
    delivery_intent: str = ""
    semantic_role: str = ""

    @field_validator("placeholder")
    @classmethod
    def _placeholder_shape(cls, value: str) -> str:
        if not (value.startswith("[[DIALOGUE_EVENT_") and value.endswith("]]")):
            raise ValueError("DialogueEventMeta.placeholder must be [[DIALOGUE_EVENT_<n>]]")
        return value

    @field_validator("speaker_key")
    @classmethod
    def _speaker_key_shape(cls, value: str) -> str:
        if not _PLACEHOLDER_KEY_RE.match(value):
            raise ValueError("speaker_key must be a stable UPPER_SNAKE_CASE semantic key")
        return value


class ActionBeatMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    beat_id: str = Field(min_length=1)
    order: int
    description: str = Field(min_length=1)
    kind: Literal["INSTANT", "TRANSITION", "SUSTAINED", "ENDING"] = "INSTANT"
    spatial_blocking: tuple[SpatialBlockingIntent, ...] = ()
    spatial_owner_keys: tuple[str, ...] = ()
    temporal_beat_kind: str | None = None


class ReactionBeatMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    beat_id: str = Field(min_length=1)
    order: int
    speaker_key: str = Field(min_length=1)
    description: str = Field(min_length=1)
    temporal_beat_kind: str | None = None


class ShotBoundary(BaseModel):
    """One resolved Shot's start: which beat_id begins it and (for every
    shot after the first) the real cut timestamp. Derived exclusively
    from ``TemporalPerformancePlan.beats`` (``compute_shot_boundaries``)
    -- never independently authored, never inferred by the Composer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    shot_index: int = Field(ge=1)
    first_beat_id: str = Field(min_length=1)
    cut_at_sec: float | None = None

    @model_validator(mode="after")
    def _cut_required_iff_later_shot(self) -> ShotBoundary:
        if self.shot_index > 1 and self.cut_at_sec is None:
            raise ValueError("cut_at_sec required for shot_index > 1")
        if self.shot_index == 1 and self.cut_at_sec is not None:
            raise ValueError("shot_index 1 must not carry a cut timestamp")
        return self


def compute_shot_boundaries(plan: TemporalPerformancePlan) -> tuple[ShotBoundary, ...]:
    """The only sanctioned way to derive Shot boundaries -- reads
    ``TemporalBeat.shot_index``/``shot_cut_at_sec`` off the already-
    validated plan (see ``TemporalPerformancePlan._shot_sequence_valid``),
    never re-decides shot placement itself."""
    boundaries: list[ShotBoundary] = []
    seen: set[int] = set()
    for beat in plan.beats:
        if beat.shot_index not in seen:
            seen.add(beat.shot_index)
            boundaries.append(
                ShotBoundary(
                    shot_index=beat.shot_index,
                    first_beat_id=beat.beat_id,
                    cut_at_sec=beat.shot_cut_at_sec,
                )
            )
    return tuple(boundaries)


class PromptCompositionPacket(BaseModel):
    """Read-only projection of existing typed production authority.

    Never a second independently-authored version of dialogue, camera,
    speaker, or reference authority -- a composition DTO/IR, not a
    parallel ``ClipSpec``. Excludes DB/review metadata, Candidate/
    canonical paths, production-contract prose, and safety explanations;
    the Composer never sees backend control-plane state.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["h3-prompt-composition-packet-v3"] = "h3-prompt-composition-packet-v3"
    temporal_plan_sha256: str = Field(min_length=1)
    task_role: Literal["START", "CONTINUE"]
    has_audio_reference: bool
    style: str
    location_environment: str
    continuity_intent: str
    camera_intent: str
    shot_intent: ShotIntent | None = None
    emotion_intent: str = ""
    character_keys: tuple[str, ...] = Field(min_length=1)
    action_beats: tuple[ActionBeatMeta, ...] = ()
    dialogue_events: tuple[DialogueEventMeta, ...] = ()
    reaction_beats: tuple[ReactionBeatMeta, ...] = ()
    soundscape_intent: str
    music_intent: str
    ending_state_intent: str = Field(min_length=1)
    # Always derived via compute_shot_boundaries(plan) inside
    # project_composition_packet_from_temporal_plan -- never independently
    # authored. Defaults to one shot (shot_index=1, no cut) for every
    # existing single-shot plan, so this is additive/non-breaking.
    shot_boundaries: tuple[ShotBoundary, ...] = Field(min_length=1)

    def beat_shot_index(self) -> dict[str, int]:
        """beat_id -> shot_index, by walking the authoritative beat_id
        sequence and bumping at each ShotBoundary.first_beat_id."""
        boundary_starts = {b.first_beat_id: b.shot_index for b in self.shot_boundaries}
        mapping: dict[str, int] = {}
        current = 1
        for beat_id in self.authoritative_beat_id_sequence():
            if beat_id in boundary_starts:
                current = boundary_starts[beat_id]
            mapping[beat_id] = current
        return mapping

    @field_validator("character_keys")
    @classmethod
    def _character_keys_shape(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for key in value:
            if not _PLACEHOLDER_KEY_RE.match(key):
                raise ValueError(f"character key {key!r} must be UPPER_SNAKE_CASE")
        return value

    @model_validator(mode="after")
    def _dialogue_order_and_placeholders_consistent(self) -> PromptCompositionPacket:
        orders = [event.order for event in self.dialogue_events]
        if orders != sorted(orders) or len(set(orders)) != len(orders):
            raise ValueError("dialogue_events must have unique, ascending order")
        expected_placeholders = [
            f"[[DIALOGUE_EVENT_{i + 1}]]" for i in range(len(self.dialogue_events))
        ]
        actual_placeholders = [event.placeholder for event in self.dialogue_events]
        if actual_placeholders != expected_placeholders:
            raise ValueError("dialogue_events placeholders must be DIALOGUE_EVENT_1..N in order")
        return self

    def canonical_bytes(self) -> bytes:
        """Deterministic serialization for hashing: stable field/list
        ordering (pydantic model_dump on a frozen model with tuple fields
        already orders deterministically), stable enum values, no
        timestamps/UUIDs/ORM objects/unordered collections anywhere in
        this model -- the same typed authority must always produce the
        same bytes."""
        payload = self.model_dump(mode="json")
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
            "utf-8"
        )

    def canonical_sha256(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()

    def authoritative_beat_id_sequence(self) -> tuple[str, ...]:
        """The ONE authoritative order the Composer must reproduce (via
        BeatSegment.beat_ids across all fields) -- combines action,
        dialogue, and reaction beats by their shared ``order`` (assigned
        from the same TemporalPerformancePlan they were projected from)."""
        entries: list[tuple[int, str]] = [
            *((b.order, b.beat_id) for b in self.action_beats),
            *((d.order, d.beat_id) for d in self.dialogue_events),
            *((r.order, r.beat_id) for r in self.reaction_beats),
        ]
        entries.sort(key=lambda e: e[0])
        return tuple(beat_id for _, beat_id in entries)

    def authoritative_event_sequence(self) -> tuple[dict[str, Any], ...]:
        """Returns the unified authoritative event sequence across action, dialogue,
        and reaction beats sorted strictly by `order`."""
        entries: list[tuple[int, dict[str, Any]]] = []
        for b in self.action_beats:
            entries.append((
                b.order,
                {
                    "beat_id": b.beat_id,
                    "order": b.order,
                    "event_type": b.temporal_beat_kind or "PHYSICAL_ACTION",
                    "kind": b.kind,
                    "description": b.description,
                    "spatial_blocking": b.spatial_blocking,
                    "spatial_owner_keys": b.spatial_owner_keys,
                },
            ))
        for d in self.dialogue_events:
            entries.append((
                d.order,
                {
                    "beat_id": d.beat_id,
                    "order": d.order,
                    "event_type": "DIALOGUE_EVENT",
                    "placeholder": d.placeholder,
                    "speaker_key": d.speaker_key,
                    "delivery_intent": d.delivery_intent,
                    "semantic_role": d.semantic_role,
                },
            ))
        for r in self.reaction_beats:
            entries.append((
                r.order,
                {
                    "beat_id": r.beat_id,
                    "order": r.order,
                    "event_type": r.temporal_beat_kind or "LISTENER_REACTION",
                    "speaker_key": r.speaker_key,
                    "description": r.description,
                },
            ))
        entries.sort(key=lambda e: e[0])
        return tuple(entry for _, entry in entries)

    def authoritative_spatial_beats(self) -> tuple[ActionBeatMeta, ...]:
        """Returns only beats containing spatial blocking intents, ordered strictly by `order`."""
        spatial = [b for b in self.action_beats if len(b.spatial_blocking) > 0]
        spatial.sort(key=lambda b: b.order)
        return tuple(spatial)


def project_composition_packet_from_temporal_plan(
    plan: TemporalPerformancePlan,
    *,
    task_role: Literal["START", "CONTINUE"],
    has_audio_reference: bool,
    style: str,
    location_environment: str,
    continuity_intent: str,
    camera_intent: str,
    shot_intent: ShotIntent | None = None,
    emotion_intent: str = "",
    character_keys: tuple[str, ...],
    soundscape_intent: str,
    music_intent: str,
    ending_state_intent: str,
    dialogue_language: str = "English",
) -> PromptCompositionPacket:
    """The ONLY sanctioned way to build a PromptCompositionPacket for a
    plan-governed Clip: every action_beats/dialogue_events/reaction_beats
    entry is derived directly from ``plan.beats``, never independently
    authored -- this is what makes the packet a read-only projection
    rather than a second planner. Beats whose kind doesn't map to one of
    the three Meta types (e.g. CAMERA_PROGRESS, SETTLE_HOLD) are folded
    into ``camera_intent``/left for the Composer to phrase via
    ``ActionBeatMeta`` with a matching description -- callers should
    prefer emitting those as PHYSICAL_ACTION/ENDING_STATE beats so every
    beat has an authoritative Meta and a place in the beat_id sequence."""
    action_beats: list[ActionBeatMeta] = []
    dialogue_events: list[DialogueEventMeta] = []
    reaction_beats: list[ReactionBeatMeta] = []
    dialogue_ordinal = 0
    for beat in plan.beats:
        if beat.kind == "DIALOGUE_EVENT":
            dialogue_ordinal += 1
            dialogue_events.append(
                DialogueEventMeta(
                    beat_id=beat.beat_id,
                    placeholder=f"[[DIALOGUE_EVENT_{dialogue_ordinal}]]",
                    speaker_key=beat.active_speaker_key or "UNKNOWN_SPEAKER",
                    order=beat.order,
                    language=dialogue_language,
                    delivery_intent=beat.speech_rate,
                    semantic_role=beat.description,
                )
            )
        elif beat.kind in ("LISTENER_REACTION", "SPEAKER_HANDOFF"):
            reaction_beats.append(
                ReactionBeatMeta(
                    beat_id=beat.beat_id,
                    order=beat.order,
                    speaker_key=beat.active_speaker_key
                    or (
                        beat.involved_character_keys[0]
                        if beat.involved_character_keys
                        else "UNKNOWN"
                    ),
                    description=beat.description,
                    temporal_beat_kind=beat.kind,
                )
            )
        else:
            duration_map: dict[
                TemporalBeatDuration, Literal["INSTANT", "TRANSITION", "SUSTAINED", "ENDING"]
            ] = {
                "INSTANT": "INSTANT",
                "TRANSITION": "TRANSITION",
                "SUSTAINED": "SUSTAINED",
                "ENDING": "ENDING",
            }
            action_beats.append(
                ActionBeatMeta(
                    beat_id=beat.beat_id,
                    order=beat.order,
                    description=beat.description,
                    kind=duration_map[beat.duration_kind],
                    spatial_blocking=beat.spatial_blocking,
                    spatial_owner_keys=beat.spatial_owner_keys,
                    temporal_beat_kind=beat.kind,
                )
            )
    return PromptCompositionPacket(
        temporal_plan_sha256=plan.canonical_sha256(),
        task_role=task_role,
        has_audio_reference=has_audio_reference,
        style=style,
        location_environment=location_environment,
        continuity_intent=continuity_intent,
        camera_intent=camera_intent,
        shot_intent=shot_intent,
        emotion_intent=emotion_intent,
        character_keys=character_keys,
        action_beats=tuple(action_beats),
        dialogue_events=tuple(dialogue_events),
        reaction_beats=tuple(reaction_beats),
        soundscape_intent=soundscape_intent,
        music_intent=music_intent,
        ending_state_intent=ending_state_intent,
        shot_boundaries=compute_shot_boundaries(plan),
    )


# --------------------------------------------------------------------------
# PromptDraft -- strict structured Composer output.
# --------------------------------------------------------------------------


class BeatSegment(BaseModel):
    """One ordered piece of ``detailed_description`` prose, explicitly
    tied to the beat_id(s) it describes. Adjacent compatible non-dialogue
    beats MAY be described together in one segment (directive Sec. 23) --
    a Beat is not forced into one-sentence-per-beat -- but the segment's
    ``beat_ids`` must appear in the same relative order as the packet's
    authoritative sequence, with none skipped, reordered, or invented."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    beat_ids: tuple[str, ...] = Field(min_length=1)
    text: str = Field(min_length=1)


class PromptDraft(BaseModel):
    """Structured Composer output. Placeholder replacement is the ONLY
    transformation the deterministic finalizer performs on this text --
    no regex rewriting, substring deletion, sentence merging, or
    paraphrasing (see module docstring). ``beat_segments`` replaces a
    single opaque ``detailed_description_text`` paragraph so beat
    ordering can be validated STRUCTURALLY rather than guessed by regex
    over natural prose (directive Sec. 22-23)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["h3-prompt-draft-v2"] = "h3-prompt-draft-v2"
    summary_text: str = Field(min_length=1)
    camera_text: str = ""
    performance_text: str = ""
    beat_segments: tuple[BeatSegment, ...] = Field(min_length=1)
    soundscape_text: str = Field(min_length=1)
    music_text: str = Field(min_length=1)

    @property
    def detailed_description_text(self) -> str:
        """Assembled prose for finalization/legacy call sites -- derived,
        never independently settable, so ``beat_segments`` stays the one
        source of truth for ordering validation."""
        all_segments = " ".join(segment.text for segment in self.beat_segments)
        parts: list[str] = []
        if self.camera_text and self.camera_text.strip() and self.camera_text.strip() not in all_segments:
            parts.append(self.camera_text.strip())
        if self.performance_text and self.performance_text.strip() and self.performance_text.strip() not in all_segments:
            parts.append(self.performance_text.strip())
        parts.append(all_segments)
        return " ".join(parts)

    def canonical_bytes(self) -> bytes:
        payload = self.model_dump(mode="json")
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
            "utf-8"
        )

    def canonical_sha256(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()


# --------------------------------------------------------------------------
# Static draft-level validation (RAW DRAFT gates).
# --------------------------------------------------------------------------

_PLACEHOLDER_TOKEN_RE = re.compile(r"\[\[([A-Z0-9_]+)\]\]")
_RESERVED_H3_SYNTAX_RE = re.compile(
    r"<Subject\b|<Picture\b|<Audio\b|<Video\b|\(S\d+\)|<d>|</d>", re.I
)
# A bare (unbracketed) internal semantic key is exactly as dangerous as a
# raw H3 syntax leak -- it means the Composer wrote CHARACTER_1 as prose
# instead of the required [[CHARACTER_1]] placeholder, so the finalizer's
# placeholder-substitution pass never sees it and it survives verbatim
# into the model-facing prompt (the real defect found in
# V3_REAL_COMPOSER_BASELINE_1). Checked against text with every VALID
# bracketed placeholder already stripped, so a legitimate [[CHARACTER_1]]
# never trips this.
_BARE_INTERNAL_IDENTIFIER_RE = re.compile(
    r"\b(CHARACTER_[A-Z0-9_]+|DIALOGUE_EVENT_\d+|VOICE_REFERENCE_[A-Z0-9_]+)\b"
)
# Backend control-plane vocabulary that must never reach H3 -- defense in
# depth on top of the structural fix (dialogue segments are
# placeholder-only, so a "says the authorized line" framing can no
# longer be composed in the first place; this catches it if it leaks
# into summary/soundscape/music prose instead).
_BACKEND_CONTROL_PLANE_RE = re.compile(
    r"\bauthorized (?:line|dialogue|speech)\b|\bproduction authority\b|\bspeech contract\b",
    re.I,
)

# Phrasing that implies continuing speech, trailing words, or unmodeled
# vocalization outside dialogue events (e.g. 'finishes the thought',
# 'continues speaking') is strictly forbidden anywhere in prompt prose.
_UNAUTHORIZED_CONTINUED_SPEECH_RE = re.compile(
    r"\b(?:finishes?\s+(?:the\s+)?thought|continues?\s+speaking|explains?\s+further|adds\b|trailing\s+speech)\b",
    re.I,
)

_FIELD_ALLOWED_PLACEHOLDER_PREFIXES: dict[str, tuple[str, ...]] = {
    "summary_text": ("CHARACTER_", "VOICE_REFERENCE_"),
    "camera_text": ("CHARACTER_", "VOICE_REFERENCE_"),
    "performance_text": ("CHARACTER_", "VOICE_REFERENCE_"),
    "detailed_description_text": ("CHARACTER_", "VOICE_REFERENCE_", "DIALOGUE_EVENT_"),
    "soundscape_text": (),
    "music_text": (),
}


class DraftValidationError(RuntimeError):
    """Raised with a structured, machine-classifiable error code list --
    exactly what a bounded structural repair attempt (see
    ``compose_prompt_draft``) is permitted to see."""

    def __init__(self, errors: tuple[str, ...]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def validate_v3_dimension_coverage(
    draft: PromptDraft, packet: PromptCompositionPacket
) -> tuple[str, ...]:
    """Verify that authoritative camera and emotional/acting dimensions
    projected into PromptCompositionPacket survive to PromptDraft."""
    errors: list[str] = []
    has_moving_camera = bool(
        (packet.shot_intent is not None and packet.shot_intent.camera_movement != "STATIC")
        or (packet.camera_intent and "static" not in packet.camera_intent.lower())
    )
    if has_moving_camera and not draft.camera_text.strip():
        errors.append("MISSING_CAMERA_PROSE")
    if packet.emotion_intent and packet.emotion_intent.strip() and not draft.performance_text.strip():
        errors.append("MISSING_PERFORMANCE_PROSE")
    return tuple(errors)


def validate_prompt_draft(draft: PromptDraft, packet: PromptCompositionPacket) -> tuple[str, ...]:
    """RAW DRAFT gates. Conservative: detects strong structural failures
    only (schema validity is enforced by pydantic already; this adds
    reserved-token/placeholder-scope/order/adjacency/beat-sequence
    checks) -- never claims to "prove good English." Returns an empty
    tuple when clean."""
    errors: list[str] = []
    fields: dict[str, str] = {
        "summary_text": draft.summary_text,
        "camera_text": draft.camera_text,
        "performance_text": draft.performance_text,
        "detailed_description_text": draft.detailed_description_text,
        "soundscape_text": draft.soundscape_text,
        "music_text": draft.music_text,
    }
    known_character_keys = set(packet.character_keys)
    known_dialogue_placeholders = [
        event.placeholder.strip("[]") for event in packet.dialogue_events
    ]

    for field_name, text in fields.items():
        if _RESERVED_H3_SYNTAX_RE.search(text):
            errors.append(f"RESERVED_H3_SYNTAX_LEAK:{field_name}")
        if _BACKEND_CONTROL_PLANE_RE.search(text):
            errors.append(f"NO_BACKEND_CONTROL_PLANE_PROSE:{field_name}")
        if field_name != "detailed_description_text" and _UNAUTHORIZED_CONTINUED_SPEECH_RE.search(text):
            errors.append(f"UNAUTHORIZED_CONTINUED_SPEECH_IMPLICATION:{field_name}")
        allowed_prefixes = _FIELD_ALLOWED_PLACEHOLDER_PREFIXES[field_name]
        for match in _PLACEHOLDER_TOKEN_RE.finditer(text):
            key = match.group(1)
            if not any(key.startswith(prefix) for prefix in allowed_prefixes):
                errors.append(f"PLACEHOLDER_OUT_OF_SCOPE:{field_name}:{key}")
            elif key.startswith("CHARACTER_") and key not in known_character_keys:
                errors.append(f"UNKNOWN_CHARACTER_PLACEHOLDER:{field_name}:{key}")
        # RAW_CHARACTER_PLACEHOLDER_SYNTAX / NO_PLAIN_INTERNAL_CHARACTER_IDENTIFIER:
        # every real placeholder must use [[...]] bracket syntax -- a bare
        # CHARACTER_1/DIALOGUE_EVENT_1/VOICE_REFERENCE_A token is invalid
        # anywhere in draft text, not merely tolerated-then-unresolved.
        text_minus_valid_placeholders = _PLACEHOLDER_TOKEN_RE.sub("", text)
        for bare in _BARE_INTERNAL_IDENTIFIER_RE.finditer(text_minus_valid_placeholders):
            errors.append(f"NO_PLAIN_INTERNAL_CHARACTER_IDENTIFIER:{field_name}:{bare.group(1)}")

    detailed = fields["detailed_description_text"]
    found_dialogue = [
        match.group(1)
        for match in _PLACEHOLDER_TOKEN_RE.finditer(detailed)
        if match.group(1).startswith("DIALOGUE_EVENT_")
    ]
    if len(found_dialogue) != len(set(found_dialogue)):
        errors.append("DUPLICATE_DIALOGUE_PLACEHOLDER")
    missing = [key for key in known_dialogue_placeholders if key not in found_dialogue]
    if missing:
        errors.append("MISSING_DIALOGUE_PLACEHOLDER:" + ",".join(missing))
    extra = [key for key in found_dialogue if key not in known_dialogue_placeholders]
    if extra:
        errors.append("UNAUTHORIZED_DIALOGUE_PLACEHOLDER:" + ",".join(extra))
    if not missing and not extra and found_dialogue != known_dialogue_placeholders:
        errors.append("PLACEHOLDER_SEQUENCE_MISMATCH")

    # DIALOGUE_BEAT_PLACEHOLDER_ONLY (plan directive Sec. 5-6, the real
    # structural fix for both the "delivers the authorized line ... says"
    # duplicate-framing defect and the "</d>." double-punctuation defect):
    # a segment that references a DIALOGUE_EVENT-kind beat_id must
    # reference ONLY that one beat_id, and its text must be EXACTLY that
    # dialogue's placeholder token -- no surrounding "says"/"speaks"/
    # "delivers"/"continues"/"authorized line" prose, no trailing
    # punctuation. The Composer owns zero speech-verb semantics for a
    # dialogue beat (this also structurally satisfies
    # NO_COMPOSER_SPEECH_VERB_AROUND_DIALOGUE_PLACEHOLDER -- there is no
    # room left in the segment for a speech verb to appear). Physical
    # preparation belongs to the PRECEDING beat's segment; closure/
    # reaction belongs to the FOLLOWING beat's segment (now a real typed
    # ACTIVE_SPEAKER_CLOSURE beat, see the projector).
    dialogue_placeholder_by_beat_id = {d.beat_id: d.placeholder for d in packet.dialogue_events}
    for segment in draft.beat_segments:
        dialogue_ids_in_segment = [
            bid for bid in segment.beat_ids if bid in dialogue_placeholder_by_beat_id
        ]
        if not dialogue_ids_in_segment:
            continue
        if len(segment.beat_ids) != 1:
            errors.append("DIALOGUE_BEAT_PLACEHOLDER_ONLY:" + ",".join(segment.beat_ids))
            continue
        expected = dialogue_placeholder_by_beat_id[dialogue_ids_in_segment[0]]
        if segment.text.strip() != expected:
            errors.append(f"DIALOGUE_BEAT_PLACEHOLDER_ONLY:{dialogue_ids_in_segment[0]}")

    # Temporal beat sequence gates (plan Sec. 21): every authoritative
    # beat_id must be referenced by exactly one segment, in the packet's
    # authoritative order -- segments MAY group multiple adjacent
    # non-reordered beat_ids together (directive Sec. 23), but may never
    # skip, duplicate, invent, or reorder a beat_id.
    authoritative = packet.authoritative_beat_id_sequence()
    referenced: list[str] = []
    for segment in draft.beat_segments:
        # A "__"-prefixed id is reserved for non-beat scene-setting prose
        # (e.g. an intro sentence establishing who's present) -- it is
        # deliberately outside beat authority and excluded from sequence
        # validation; real beat_ids are lower_snake_case with no leading
        # underscore (enforced by TemporalBeat's own validator), so no
        # authored beat_id can collide with this reserved namespace.
        referenced.extend(bid for bid in segment.beat_ids if not bid.startswith("__"))
    unknown = [bid for bid in referenced if bid not in authoritative]
    if unknown:
        errors.append("NO_UNAUTHORIZED_TEMPORAL_EVENT:" + ",".join(unknown))
    if len(referenced) != len(set(referenced)):
        errors.append("TEMPORAL_BEAT_DUPLICATE_REFERENCE")
    missing_beats = [bid for bid in authoritative if bid not in referenced]
    if missing_beats:
        errors.append("ALL_REQUIRED_TEMPORAL_BEATS_REFERENCED:" + ",".join(missing_beats))
    known_referenced = [bid for bid in referenced if bid in authoritative]
    expected_order = [bid for bid in authoritative if bid in known_referenced]
    if (
        not unknown
        and len(known_referenced) == len(set(known_referenced))
        and known_referenced != expected_order
    ):
        errors.append("TEMPORAL_BEAT_SEQUENCE_MATCH")

    errors.extend(validate_v3_dimension_coverage(draft, packet))

    return tuple(errors)



# --------------------------------------------------------------------------
# PromptComposer protocol -- pluggable, never hardwired to one model.
# --------------------------------------------------------------------------


class PromptComposer(Protocol):
    """Stochastic composition boundary. Implementations may wrap any
    ``h3_studio.integrations.llm.protocol.LLMProvider`` (reused, not
    reinvented -- the same pluggable interface already used for planning)
    or be a deterministic fake for offline tests. A PromptComposer's
    output is DATA only -- never executable, never able to select
    workflows/files/model paths/reference mappings or issue commands."""

    async def compose(
        self, packet: PromptCompositionPacket, *, repair_errors: tuple[str, ...] = ()
    ) -> PromptDraft: ...


class FakePromptComposer:
    """Deterministic stub for offline regression tests -- ``uv run
    pytest`` must never require a live Qwen/llama-server (plan Step 9)."""

    def __init__(
        self,
        draft_factory: Callable[[PromptCompositionPacket, tuple[str, ...]], PromptDraft]
        | None = None,
    ) -> None:
        self._draft_factory = draft_factory

    async def compose(
        self, packet: PromptCompositionPacket, *, repair_errors: tuple[str, ...] = ()
    ) -> PromptDraft:
        if self._draft_factory is not None:
            return self._draft_factory(packet, repair_errors)
        return default_fake_draft(packet)


def default_fake_draft(packet: PromptCompositionPacket) -> PromptDraft:
    """A structurally-correct, deliberately plain draft -- used as the
    default fake-composer output for regression tests that only need a
    valid draft shape, not prose quality. One BeatSegment per
    authoritative beat_id (the simplest valid grouping -- a real Composer
    may legitimately merge adjacent non-dialogue beats into one segment,
    per directive Sec. 23, but this fake does not need to)."""
    action_by_id = {b.beat_id: b for b in packet.action_beats}
    reaction_by_id = {b.beat_id: b for b in packet.reaction_beats}
    dialogue_by_id = {d.beat_id: d for d in packet.dialogue_events}
    character_refs = " and ".join(f"[[{key}]]" for key in packet.character_keys)

    segments: list[BeatSegment] = [
        BeatSegment(
            beat_ids=("__intro__",),
            text=f"{character_refs} are present. {packet.camera_intent}".strip(),
        )
    ]
    for beat_id in packet.authoritative_beat_id_sequence():
        if beat_id in dialogue_by_id:
            text = dialogue_by_id[beat_id].placeholder
        elif beat_id in action_by_id:
            text = action_by_id[beat_id].description
        else:
            text = reaction_by_id[beat_id].description
        segments.append(BeatSegment(beat_ids=(beat_id,), text=text))
    # __intro__ is scene-setting prose only, not part of the authoritative
    # beat sequence -- validate_prompt_draft ignores unknown-but-explicitly-
    # underscore-wrapped ids only if we exclude it here; keep it out of the
    # authoritative-comparison path by not letting it collide with any real
    # beat_id (real beat_ids are lower_snake_case without leading '__').
    camera_text = packet.camera_intent.strip() if packet.camera_intent else ""
    performance_text = packet.emotion_intent.strip() if packet.emotion_intent else ""

    return PromptDraft(
        summary_text=f"[{'video continuation' if packet.task_role == 'CONTINUE' else 'reference generation'}"
        f"{' + audio reference' if packet.has_audio_reference else ''}] {packet.style}".strip(),
        camera_text=camera_text,
        performance_text=performance_text,
        beat_segments=tuple(segments),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )


# --------------------------------------------------------------------------
# Bounded, packet-locked, structural-only repair protocol.
# --------------------------------------------------------------------------


class CompositionAttemptResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    attempt_number: int
    packet_sha256: str
    draft_sha256: str | None = None
    errors: tuple[str, ...] = ()
    passed: bool


class CompositionOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    attempts: tuple[CompositionAttemptResult, ...]
    draft: PromptDraft | None
    first_composition_pass: bool
    failed: bool


async def compose_prompt_draft(
    packet: PromptCompositionPacket, composer: PromptComposer
) -> CompositionOutcome:
    """Attempt 1 -> static validation. If invalid: exactly ONE structured
    repair attempt, receiving the same typed facts / placeholder set /
    policy plus only the structured validation error list -- no
    permission to add events, rewrite dialogue, or change camera/
    references/duration/story (the packet SHA is asserted identical
    across attempts to prove this). Still invalid after that:
    PROMPT_COMPOSITION_FAILED, never silent infinite regeneration."""
    packet_sha = packet.canonical_sha256()
    attempts: list[CompositionAttemptResult] = []

    draft = await composer.compose(packet)
    errors = validate_prompt_draft(draft, packet)
    attempts.append(
        CompositionAttemptResult(
            attempt_number=1,
            packet_sha256=packet_sha,
            draft_sha256=draft.canonical_sha256(),
            errors=errors,
            passed=not errors,
        )
    )
    if not errors:
        return CompositionOutcome(
            attempts=tuple(attempts), draft=draft, first_composition_pass=True, failed=False
        )

    repair_draft = await composer.compose(packet, repair_errors=errors)
    repair_packet_sha = packet.canonical_sha256()
    if repair_packet_sha != packet_sha:
        # The repair call must never receive a mutated packet -- this
        # would be permission to add events/change story, which the
        # repair protocol forbids by construction.
        raise DraftValidationError(("REPAIR_PACKET_AUTHORITY_CHANGED",))
    repair_errors = validate_prompt_draft(repair_draft, packet)
    attempts.append(
        CompositionAttemptResult(
            attempt_number=2,
            packet_sha256=repair_packet_sha,
            draft_sha256=repair_draft.canonical_sha256(),
            errors=repair_errors,
            passed=not repair_errors,
        )
    )
    if not repair_errors:
        return CompositionOutcome(
            attempts=tuple(attempts), draft=repair_draft, first_composition_pass=False, failed=False
        )
    return CompositionOutcome(
        attempts=tuple(attempts), draft=None, first_composition_pass=False, failed=True
    )


# --------------------------------------------------------------------------
# Deterministic H3 Finalizer -- placeholder replacement + assembly ONLY.
# --------------------------------------------------------------------------


class PromptFinalizationError(RuntimeError):
    pass


_DIALOGUE_VALUE_INNER_RE = re.compile(r"<d>\[[^\]]*\]\s*(.*)</d>\s*$", re.DOTALL)


def _dialogue_value_ends_with_terminal_punct(value: str) -> bool:
    """True if a finalized dialogue-event sentence's own authorized <d>
    text already ends with sentence-final punctuation -- used only to
    decide whether a redundant punctuation mark immediately following
    ``</d>`` in the surrounding (Composer-authored) text is safe to
    strip. Never inspects/mutates anything outside the dialogue value
    itself."""
    match = _DIALOGUE_VALUE_INNER_RE.search(value)
    if not match:
        return False
    return match.group(1).rstrip().endswith((".", "?", "!"))


def _format_shot_timestamp(seconds: float) -> str:
    minutes, secs = divmod(max(seconds, 0.0), 60.0)
    return f"{int(minutes):02d}:{secs:06.3f}"


def _assemble_shot_marked_detailed_description(
    draft: PromptDraft, packet: PromptCompositionPacket
) -> str:
    """Insert real ``[Shot N]``/``[Shot N] At MM:SS.mmm,`` markers between
    ``BeatSegment``s based on the packet's ``shot_boundaries`` (derived
    only from resolved TemporalPerformancePlan shot authority, never from
    Composer prose or guessed by regex). A single-shot packet (the
    default for every existing caller) produces byte-identical output to
    the pre-multi-shot behavior: one leading ``[Shot 1]`` marker, no
    later markers."""
    beat_shot_index = packet.beat_shot_index()
    cut_by_shot = {b.shot_index: b.cut_at_sec for b in packet.shot_boundaries}
    parts: list[str] = []
    current_shot = 0
    camera_inserted = False
    performance_inserted = False
    all_segments_text = " ".join(segment.text for segment in draft.beat_segments)
    for segment in draft.beat_segments:
        shot = beat_shot_index.get(segment.beat_ids[0], 1)
        if shot != current_shot:
            if shot == 1:
                parts.append(_SHOT_MARKER_TEMPLATE.format(n=1))
                if draft.camera_text and draft.camera_text.strip() and not camera_inserted:
                    if draft.camera_text.strip() not in all_segments_text:
                        parts.append(draft.camera_text.strip())
                    camera_inserted = True
                if draft.performance_text and draft.performance_text.strip() and not performance_inserted:
                    if draft.performance_text.strip() not in all_segments_text:
                        parts.append(draft.performance_text.strip())
                    performance_inserted = True
            else:
                cut = cut_by_shot[shot]
                assert cut is not None  # enforced by ShotBoundary validator
                parts.append(f"[Shot {shot}] At {_format_shot_timestamp(cut)},")
            current_shot = shot
        parts.append(segment.text)
    return " ".join(parts)


def _finalize_prompt_draft_sections(
    draft: PromptDraft,
    *,
    subject_definitions_text: str,
    retention_analysis_text: str,
    character_placeholder_values: dict[str, str],
    dialogue_placeholder_values: dict[str, str],
    packet: PromptCompositionPacket | None = None,
) -> tuple[str, str, str, str, str, str]:
    """The section-tuple half of finalization, factored out so callers that
    need the individual ``"header:\\ncontent"`` strings (e.g. the
    ``H3ExecutionPromptResult`` adapter's ``sections`` dict, built the same
    way the real V1/V2 compiler builds its ``section_map``) don't have to
    re-split the assembled text. ``finalize_prompt_draft`` below is a thin
    wrapper that joins this tuple -- no behavior difference.

    ``packet`` is optional only for narrow legacy/internal callers that
    never had multi-shot authority to begin with; every real production
    call site passes it so Shot markers are derived from real shot
    authority rather than the single-shot fallback."""

    def _replace(text: str) -> str:
        def repl(match: re.Match[str]) -> str:
            key = match.group(1)
            if key in dialogue_placeholder_values:
                return dialogue_placeholder_values[key]
            if key in character_placeholder_values:
                return character_placeholder_values[key]
            raise PromptFinalizationError(f"UNRESOLVED_PLACEHOLDER:{key}")

        result = _PLACEHOLDER_TOKEN_RE.sub(repl, text)
        # Defense-in-depth (plan directive Sec. 7): with dialogue segments
        # now structurally placeholder-only, a "</d>." double-termination
        # should no longer be composable -- but if a dialogue value's own
        # <d>...</d> content already ends with terminal punctuation, strip
        # any immediately-following redundant terminal mark from the
        # SURROUNDING text. Never touches content inside <d>...</d> itself.
        for value in dialogue_placeholder_values.values():
            if _dialogue_value_ends_with_terminal_punct(value):
                for punct in (".", "?", "!"):
                    result = result.replace(value + punct, value)
        return result

    if packet is not None:
        detailed_description_raw = _assemble_shot_marked_detailed_description(draft, packet)
    else:
        detailed_description_raw = f"{_SHOT_MARKER_TEMPLATE.format(n=1)} {draft.detailed_description_text}"

    return (
        f"subject_definitions:\n{subject_definitions_text}",
        f"summary:\n{_replace(draft.summary_text)}",
        f"retention_analysis:\n{retention_analysis_text}",
        f"detailed_description:\n{_replace(detailed_description_raw)}",
        f"overall_soundscape:\n{_replace(draft.soundscape_text)}",
        f"non_diegetic_music:\n{_replace(draft.music_text)}",
    )


_UNRESOLVED_INTERNAL_IDENTIFIER_RE = re.compile(
    r"\[\[[A-Z0-9_]+\]\]|\bCHARACTER_[A-Z0-9_]+\b|\bDIALOGUE_EVENT_\d+\b|\bVOICE_REFERENCE_[A-Z0-9_]+\b"
)
_POST_D_TAG_PUNCTUATION_RE = re.compile(r"</d>[.?!]")

# Ref2VA shot grammar (plan directive Sec. 4-5, extended Sec. 10-11): an
# ordinary single-shot target's detailed_description opens with a bare
# "[Shot 1]" marker -- no timestamp. A real later cut (real resolved
# TemporalPerformancePlan shot authority -- see ShotBoundary/
# compute_shot_boundaries, never invented by the Composer or guessed by
# regex) uses "[Shot N] At MM:SS.mmm, ..." with strictly increasing
# timestamps. A TemporalBeat is never forced to become a Shot boundary on
# its own -- one Shot normally contains multiple beats.
_SHOT_MARKER_TEMPLATE = "[Shot {n}]"
_SHOT_MARKER_RE = re.compile(r"\[Shot (\d+)\](?:\s+At\s+(\d{1,3}:\d{2}(?:\.\d{1,3})?),)?")


def evaluate_v3_final_prompt_gates(
    final_text: str,
    *,
    expected_shot_count: int = 1,
    expected_camera_coverage: bool = False,
    expected_emotion_coverage: bool = False,
) -> tuple[str, ...]:
    """FINAL PROMPT gates (plan directive Sec. 17), checked once against
    the fully assembled, finalized six-section text -- fail-closed
    defense-in-depth on top of the RAW DRAFT gates (``validate_prompt_draft``)
    and the structural single-owner fixes, not the primary mechanism.
    ``expected_shot_count`` comes from the real resolved
    TemporalPerformancePlan (``plan.shot_count()``) -- never guessed from
    the text itself. Returns an empty tuple when clean."""
    errors: list[str] = []
    if _UNRESOLVED_INTERNAL_IDENTIFIER_RE.search(final_text):
        errors.append("UNRESOLVED_INTERNAL_IDENTIFIER_COUNT")
    if _BACKEND_CONTROL_PLANE_RE.search(final_text):
        errors.append("BACKEND_CONTROL_PLANE_LANGUAGE")
    if _POST_D_TAG_PUNCTUATION_RE.search(final_text):
        errors.append("NO_EXTRA_POST_D_TAG_PUNCTUATION")
    text_without_dialogue = re.sub(r"<d>.*?</d>", "", final_text, flags=re.DOTALL)
    if _UNAUTHORIZED_CONTINUED_SPEECH_RE.search(text_without_dialogue):
        errors.append("UNAUTHORIZED_CONTINUED_SPEECH_IMPLICATION")

    shots = list(_SHOT_MARKER_RE.finditer(final_text))
    if not shots:
        errors.append("FIRST_SHOT_MARKER_PRESENT")
    else:
        first_number, first_timestamp = shots[0].group(1), shots[0].group(2)
        if first_number != "1":
            errors.append("FIRST_SHOT_MARKER_PRESENT")
        if first_timestamp is not None:
            errors.append("FIRST_SHOT_HAS_NO_TIMESTAMP")
        prev_ts: str | None = None
        for shot in shots[1:]:
            ts = shot.group(2)
            if ts is None or (prev_ts is not None and ts <= prev_ts):
                errors.append("LATER_SHOT_TIMESTAMPS_STRICTLY_INCREASING")
                break
            prev_ts = ts
        if len(shots) != expected_shot_count:
            errors.append("SHOT_COUNT_MATCHES_RESOLVED_CAMERA_AUTHORITY")

    if expected_camera_coverage:
        camera_pattern = re.compile(
            r"\b(camera|push-in|push in|dolly|pan|tilt|zoom|tracking|two-shot|medium shot|close-up|tight medium|framing)\b",
            re.I,
        )
        if not camera_pattern.search(final_text):
            errors.append("MISSING_CAMERA_COVERAGE")

    if expected_emotion_coverage:
        emotion_pattern = re.compile(
            r"\b(apprehension|confidence|confident|composed|emotion|resolve|resolute|expression|acting|demeanor|curiosity|vigilant|solemn|calm)\b",
            re.I,
        )
        if not emotion_pattern.search(final_text):
            errors.append("MISSING_EMOTION_COVERAGE")

    return tuple(errors)


def finalize_prompt_draft(
    draft: PromptDraft,
    *,
    subject_definitions_text: str,
    retention_analysis_text: str,
    character_placeholder_values: dict[str, str],
    dialogue_placeholder_values: dict[str, str],
    packet: PromptCompositionPacket | None = None,
) -> str:
    """Deterministic finalization: placeholder replacement + official
    six-section assembly + whitespace normalization only. Never regex-
    rewrites, deletes, merges, or paraphrases Composer prose -- if a
    draft's prose is bad, the fix is to reject/repair the DRAFT (see
    ``compose_prompt_draft``), never to patch arbitrary text here. This
    determinism is what makes server-side re-finalization (T2-H0A's split
    verification) a meaningful, non-stochastic origin check.

    Single-owner dialogue-event finalization (plan Step 11): each
    ``[[DIALOGUE_EVENT_n]]`` placeholder is replaced wholesale by the one
    complete authoritative local event sentence (speaker identity + voice
    reference + delivery + speaking verb + exact ``<d>`` block) --
    the Composer supplies only the placeholder token, never any part of
    that sentence itself, so there is exactly one owner of that sentence's
    semantics and no way for duplicate/split phrasing to reappear.

    ``packet`` supplies real Shot-boundary authority (Sec. 10-11); every
    real production call site passes it. Omitting it falls back to the
    pre-multi-shot single "[Shot 1]" behavior.
    """
    sections = _finalize_prompt_draft_sections(
        draft,
        subject_definitions_text=subject_definitions_text,
        retention_analysis_text=retention_analysis_text,
        character_placeholder_values=character_placeholder_values,
        dialogue_placeholder_values=dialogue_placeholder_values,
        packet=packet,
    )
    return "\n\n".join(sections)


# --------------------------------------------------------------------------
# T2-H0A split verification -- deterministic re-finalization only, never a
# second Composer call.
#
# Trust-anchor design (plan Step 13): the Composer is invoked exactly once,
# INSIDE the trusted server-side request-preparation boundary (the same
# boundary that already computes ``execution_snapshot_json``/
# ``production_contract_snapshot_json`` server-side today, never accepting
# either as caller-supplied content) -- never accepted as an already-
# composed artifact arriving from outside that boundary. A
# ``CandidateGenerationRequest`` has no field through which a caller can
# supply ``PromptDraft`` contents; only typed creative authority
# (ClipSpec-derived) crosses that boundary. The frozen ``PromptDraft`` +
# ``PromptCompositionPacket`` are then persisted into the Candidate's
# existing ``execution_snapshot_json`` column (backend-written only, same
# trust pattern as ``production_contract_snapshot_json`` -- NO schema
# migration required). Verification later re-runs ONLY
# ``finalize_prompt_draft`` (deterministic) against that server-resolved,
# already-persisted frozen draft and compares the result's SHA256 against
# ``Candidate.final_prompt`` -- it never re-invokes the (stochastic)
# Composer and never trusts a caller-supplied draft/SHA claim.
# --------------------------------------------------------------------------


class V3OriginVerificationResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    server_refinalized_prompt_sha256: str
    candidate_final_prompt_sha256: str
    authority_change_detected: bool
    temporal_plan_change_detected: bool
    server_compiler_origin: Literal["PASS", "FAIL"]


def verify_v3_prompt_origin(
    *,
    frozen_draft: PromptDraft,
    frozen_packet: PromptCompositionPacket,
    current_authority_packet: PromptCompositionPacket,
    candidate_final_prompt: str,
    subject_definitions_text: str,
    retention_analysis_text: str,
    character_placeholder_values: dict[str, str],
    dialogue_placeholder_values: dict[str, str],
) -> V3OriginVerificationResult:
    """T2-H0A's V3 server-side gate: deterministically re-finalize the
    server-resolved frozen draft (never re-compose) and compare against
    the Candidate's actual submitted prompt. Callers of this function
    MUST resolve ``frozen_draft``/``frozen_packet`` from server-owned
    storage (e.g. ``Candidate.execution_snapshot_json``, written only by
    ``prepare_candidate_generation`` -- never from a caller-supplied
    request field) -- this function itself only proves that IF the
    inputs are genuinely server-owned, deterministic re-finalization
    reproduces the submitted prompt byte-for-byte.

    ``current_authority_packet`` must be freshly projected from the
    Clip's CURRENT typed authority at verification time (not read back
    from storage) -- if it no longer hashes identically to
    ``frozen_packet``, the underlying dialogue/camera/reference/etc.
    authority (INCLUDING temporal beat order/timing, since
    ``temporal_plan_sha256`` is itself a packet field folded into this
    hash) changed since composition and the frozen draft is invalid
    regardless of whether re-finalization happens to still match the
    submitted prompt byte-for-byte (see the authority-invalidation
    regression in ``test_h3_prompt_composition_v3.py``).
    ``temporal_plan_change_detected`` is reported separately (a narrower
    signal folded into the same hash) purely for diagnosability."""
    authority_changed = (
        current_authority_packet.canonical_sha256() != frozen_packet.canonical_sha256()
    )
    temporal_plan_changed = (
        current_authority_packet.temporal_plan_sha256 != frozen_packet.temporal_plan_sha256
    )
    server_refinalized = finalize_prompt_draft(
        frozen_draft,
        subject_definitions_text=subject_definitions_text,
        retention_analysis_text=retention_analysis_text,
        character_placeholder_values=character_placeholder_values,
        dialogue_placeholder_values=dialogue_placeholder_values,
        packet=frozen_packet,
    )
    server_sha = hashlib.sha256(server_refinalized.encode("utf-8")).hexdigest()
    candidate_sha = hashlib.sha256(candidate_final_prompt.encode("utf-8")).hexdigest()
    origin_ok = server_sha == candidate_sha and not authority_changed
    return V3OriginVerificationResult(
        server_refinalized_prompt_sha256=server_sha,
        candidate_final_prompt_sha256=candidate_sha,
        authority_change_detected=authority_changed,
        temporal_plan_change_detected=temporal_plan_changed,
        server_compiler_origin="PASS" if origin_ok else "FAIL",
    )


# --------------------------------------------------------------------------
# Real ClipSpec -> TemporalPerformancePlan projector, and the end-to-end V3
# execution pipeline (composition + finalization) that a real Candidate-
# generation request can call in place of
# ``h3_execution_prompt.project_h3_execution_prompt``.
#
# Reuses REAL existing backend timing authority
# (``production.speech_contract.build_dialogue_timing_budget`` -- the same
# function real speech-feasibility/replan decisions already use) for every
# beat's ``feasibility_window_sec`` -- this is not a second timing authority,
# it is a typed orchestration layer over that function's own output. Every
# beat traces to a real ``ClipSpec`` field (``actions``/``dialogue_turns``/
# ``ending_state``/``planned_ending_state``/turn ``listener_behavior``) --
# never invented text.
# --------------------------------------------------------------------------


def _resolve_visual_subjects_and_conflicts(
    spec: ClipSpec,
    character_key_by_speaker: Mapping[str, str] | None = None,
    visual_reference_authority: Mapping[str, int] | None = None,
) -> tuple[dict[str, int], set[str]]:
    """Build authoritative mapping from raw/canonical character identifiers
    to locked Subject index from ReferenceAuthority, tracking any ambiguous conflicts."""
    mapping: dict[str, int] = {}
    conflicts: set[str] = set()

    def _record(key: object, subject_idx: int) -> None:
        if not key:
            return
        norm = str(key).strip().casefold()
        if not norm:
            return
        if norm in mapping and mapping[norm] != subject_idx:
            conflicts.add(norm)
        else:
            mapping[norm] = subject_idx

    # 1. Authoritative bindings on spec (derived from locked reference preset)
    for binding in spec.bindings:
        idx = binding.subject_index
        canonical = canonical_character_identity(binding)
        _record(canonical, idx)
        _record(binding.character_label, idx)
        _record(binding.entity_key, idx)
        _record(binding.speaker_key, idx)
        _record(binding.subject_key, idx)
        _record(f"Subject {idx}", idx)
        _record(f"subject_{idx}", idx)
        _record(f"s{idx}", idx)
        _record(f"CHARACTER_{idx}", idx)

    # 2. Contextual character_key_by_speaker (e.g. "speaker_key" -> "CHARACTER_A")
    if character_key_by_speaker:
        for spk, char_key in character_key_by_speaker.items():
            spk_norm = str(spk).strip().casefold()
            if spk_norm in mapping and spk_norm not in conflicts:
                _record(char_key, mapping[spk_norm])

    # 3. Explicit visual reference authority (must cross-check with locked ReferencePreset authority; never caller-forgeable)
    if visual_reference_authority:
        for char_raw, idx in visual_reference_authority.items():
            if idx < 1 or idx > 8:
                raise ValueError(
                    f"VISUAL_REFERENCE_AUTHORITY_CONFLICT: forged caller visual authority specifies "
                    f"out-of-bounds Subject {idx} (valid range is 1..8)"
                )
            norm = str(char_raw).strip().casefold()
            # If character is already bound in locked ReferencePreset authority, any disagreement is a forgery
            if norm in mapping and mapping[norm] != idx:
                raise ValueError(
                    f"VISUAL_REFERENCE_AUTHORITY_CONFLICT: forged caller visual authority for "
                    f"{char_raw!r} (attempted Subject {idx} != locked Subject {mapping[norm]})"
                )
            _record(char_raw, idx)
            _record(f"Subject {idx}", idx)
            _record(f"subject_{idx}", idx)
            _record(f"s{idx}", idx)
            _record(f"CHARACTER_{idx}", idx)

    # Remove conflicted ambiguous identifiers from direct lookup
    for c in conflicts:
        mapping.pop(c, None)

    return mapping, conflicts


def _lookup_subject_for_character(
    char_key: str,
    mapping: Mapping[str, int],
    conflicts: set[str],
    spec: ClipSpec,
) -> int:
    """Resolve one character key to its authoritative Subject index, failing closed on ambiguity."""
    norm = str(char_key).strip().casefold()
    if norm in conflicts:
        raise ValueError(f"AMBIGUOUS_CHARACTER_IDENTITY: {char_key!r} matches multiple subjects")
    if norm in mapping:
        return mapping[norm]

    # Try resolving via speaker_binding identity resolution
    by_raw, by_index = build_identity_resolution_map(spec.bindings)
    canonical = resolve_character_identity(char_key, by_raw, by_index)
    if canonical is not None:
        c_norm = canonical.casefold()
        if c_norm in conflicts:
            raise ValueError(f"AMBIGUOUS_CHARACTER_IDENTITY: {char_key!r} matches multiple subjects")
        if c_norm in mapping:
            return mapping[c_norm]

    # Local subject regex: "s1", "Subject 2", "(s3)"
    match = _LOCAL_SUBJECT_LABEL_RE.match(str(char_key).strip())
    if match is not None:
        idx = int(match.group(1))
        if idx in mapping.values():
            return idx

    raise ValueError("SPATIAL_CHARACTER_REFERENCE_UNRESOLVED")


def _resolve_visual_subject_by_character(
    spec: ClipSpec,
    character_key_by_speaker: Mapping[str, str] | None = None,
    visual_reference_authority: Mapping[str, int] | None = None,
) -> dict[str, int]:
    mapping, _ = _resolve_visual_subjects_and_conflicts(
        spec, character_key_by_speaker, visual_reference_authority
    )
    return mapping


def project_temporal_performance_plan_from_clip_spec(
    spec: ClipSpec,
    *,
    effective_new_footage_sec: float,
    character_key_by_speaker: Mapping[str, str],
    language: str = "English",
    current_environment: Any | None = None,
    previous_ending_environment: Any | None = None,
    shot_cut_requested: bool = False,
    visual_reference_authority: Mapping[str, int] | None = None,
) -> TemporalPerformancePlan:
    """Build the real WHAT/WHEN authority for a SPEECH-mode Clip from its
    validated typed authority. ``character_key_by_speaker`` maps each
    ``DialogueTurn.speaker_key``/present-binding ``speaker_key`` to a
    stable UPPER_SNAKE_CASE semantic key (the Composer never sees a
    backend ``speaker_key``/UUID directly -- see ``DialogueEventMeta``).

    Beat shape: one SUSTAINED ``OPENING_STATE`` beat (from
    ``spec.actions``) covering the silent head + a short lead-in; one
    INSTANT ``DIALOGUE_EVENT`` beat per dialogue turn, in order, with its
    ``feasibility_window_sec`` taken directly from
    ``build_dialogue_timing_budget``'s real per-turn estimate (never a
    second, independently-computed timing number); one
    ``LISTENER_REACTION`` beat after each turn (from
    ``turn.listener_behavior`` when authored, otherwise a minimal
    close-mouth/settle description derived from ``spec.continuity`` --
    never invented story content) so no dialogue beat is ever followed by
    an unexplained gap; one ENDING ``ENDING_STATE`` beat (from
    ``spec.planned_ending_state`` if present, else ``spec.ending_state``)
    covering the remainder of the target duration.
    """
    from h3_studio.production.speech_contract import (
        LongDialogueReplanRequired,
        build_dialogue_timing_budget,
    )

    ordered_turns = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
    if not ordered_turns:
        raise ValueError(
            "project_temporal_performance_plan_from_clip_spec requires at least one "
            "dialogue_turn (SILENT/NO_DIALOGUE Clips use a separate zero-vocal "
            "projection path, not this SPEECH-mode projector)"
        )
    budget = build_dialogue_timing_budget(
        spec, effective_new_footage_sec=effective_new_footage_sec, language=language
    )
    if budget.status == "BLOCK":
        # Fail closed rather than silently freezing a plan whose dialogue
        # cannot fit the available speech budget -- reuses the same
        # LongDialogueReplanRequired signal speech_contract's own
        # sentence-boundary splitter raises, so V3 and V1/V2 share one
        # long-dialogue replan authority instead of inventing a second,
        # V3-only concept for the identical real production problem.
        raise LongDialogueReplanRequired(
            "DIALOGUE_DURATION_OVER_BUDGET",
            unsafe_text=" ".join(turn.text for turn in ordered_turns),
        )
    estimate_by_order: dict[int, float] = {
        int(row["order"]): float(row["estimated_sec"]) for row in budget.per_turn_estimates
    }

    beats: list[TemporalBeat] = []
    order_counter = 0

    def _next_order() -> int:
        nonlocal order_counter
        order_counter += 1
        return order_counter

    head_sec = max(float(spec.silent_head_seconds), 0.3)
    cursor = head_sec
    visual_subjects, conflicts = _resolve_visual_subjects_and_conflicts(
        spec, character_key_by_speaker, visual_reference_authority
    )
    all_character_keys = tuple(
        dict.fromkeys(
            list(character_key_by_speaker.values())
            + [spatial.character_key for spatial in spec.spatial_beats]
            + [b.character_label for b in spec.bindings]
        )
    )
    beats.append(
        TemporalBeat(
            beat_id="opening_state",
            order=_next_order(),
            kind="OPENING_STATE",
            duration_kind="SUSTAINED",
            authority_source_type="ClipSpec",
            authority_source_key="actions",
            involved_character_keys=all_character_keys,
            feasibility_window_sec=(0.0, head_sec),
            description=spec.actions,
            spatial_blocking=tuple(spec.spatial_blocking),
        )
    )

    # Each change is a separately traceable temporal event. The stable
    # character key owns the state; subject_index is only the visual
    # projection inside SpatialBlockingIntent and never selects a speaker.
    dialogue_orders = tuple(turn.order for turn in ordered_turns)
    spatial_orders: set[int] = set()
    for spatial in spec.spatial_beats:
        expected_subject_index = _lookup_subject_for_character(
            spatial.character_key, visual_subjects, conflicts, spec
        )
        if spatial.blocking.subject_index != expected_subject_index:
            raise ValueError("SPATIAL_CHARACTER_SUBJECT_MISMATCH")
        GlobalTemporalOrder.validate_spatial(spatial.timeline_order, dialogue_orders)
        if spatial.timeline_order in spatial_orders:
            raise ValueError("GLOBAL_TEMPORAL_ORDER_DUPLICATE")
        spatial_orders.add(spatial.timeline_order)
        beats.append(
            TemporalBeat(
                beat_id=spatial.beat_id,
                order=spatial.timeline_order,
                kind="PHYSICAL_ACTION",
                duration_kind="TRANSITION",
                authority_source_type="SpatialBeatIntent",
                authority_source_key=spatial.beat_id,
                involved_character_keys=(spatial.character_key,),
                description=(
                    spatial.blocking.motion_action
                    or spatial.blocking.entry_exit_state
                    or f"[[{spatial.character_key}]] holds the authored blocking."
                ),
                spatial_blocking=(spatial.blocking,),
                spatial_owner_keys=(spatial.character_key,),
            )
        )

    for turn_index, turn in enumerate(ordered_turns):
        speaker_char = character_key_by_speaker.get(turn.speaker_key)
        if speaker_char is None:
            raise ValueError(
                f"character_key_by_speaker missing an entry for speaker_key={turn.speaker_key!r}"
            )
        est_sec = estimate_by_order.get(turn.order, 0.0)
        speech_rate = getattr(turn, "speech_rate", None)
        delivery_intent = getattr(turn, "delivery_intent", None)
        if speech_rate is not None:
            rate_phrase = speech_rate_prose(speech_rate)
        elif delivery_intent is not None:
            rate_phrase = delivery_intent_prose(delivery_intent)
        else:
            rate_phrase = ""
        dialogue_start = cursor
        dialogue_end = cursor + max(est_sec, 0.1)
        beats.append(
            TemporalBeat(
                beat_id=f"dialogue_{turn.order}",
                order=GlobalTemporalOrder.dialogue(turn.order),
                kind="DIALOGUE_EVENT",
                duration_kind="INSTANT",
                authority_source_type="DialogueTurn",
                authority_source_key=f"turn_{turn.order}",
                involved_character_keys=(speaker_char,),
                active_speaker_key=speaker_char,
                dialogue_turn_order=turn.order,
                speech_rate=rate_phrase,
                feasibility_window_sec=(dialogue_start, dialogue_end),
                description=turn.performance_intent or f"[[{speaker_char}]] speaks the line.",
            )
        )
        cursor = dialogue_end

        # Causally correct closure (plan directive Sec. 5/8/9): once a
        # finite DIALOGUE_EVENT ends, the active speaker's lexical event
        # is over -- their mouth returns to the authorized closed/resting
        # state BEFORE the listener-reaction beat is described. Without
        # this explicit typed fact, the Composer was left to infer
        # closure timing itself and produced a causally-wrong order
        # (dialogue -> listener keeps listening -> "finally" the speaker
        # closes their mouth). This is a mechanical consequence of the
        # closed-world dialogue architecture (the same "mouth closes"
        # fact V1/V2 already assert), not an invented story event.
        closure_end = cursor + 0.15
        beats.append(
            TemporalBeat(
                beat_id=f"speaker_closure_{turn.order}",
                order=GlobalTemporalOrder.closure(turn.order),
                kind="ACTIVE_SPEAKER_CLOSURE",
                duration_kind="TRANSITION",
                authority_source_type="DialogueTurn",
                authority_source_key=f"turn_{turn.order}_closure",
                involved_character_keys=(speaker_char,),
                active_speaker_key=speaker_char,
                closure_for_turn_order=turn.order,
                feasibility_window_sec=(cursor, closure_end),
                description=f"[[{speaker_char}]] finishes the line and closes their mouth, remaining silent with no further speech.",
            )
        )
        cursor = closure_end

        reaction_text = turn.listener_behavior or spec.continuity
        reaction_end = cursor + max(
            budget.listener_reaction_allowance_sec / max(1, sum(1 for _ in ordered_turns))
            if budget.listener_reaction_allowance_sec
            else 0.25,
            0.15,
        )
        other_characters = tuple(key for key in all_character_keys if key != speaker_char)
        beats.append(
            TemporalBeat(
                beat_id=f"reaction_{turn.order}",
                order=GlobalTemporalOrder.reaction(turn.order),
                kind="LISTENER_REACTION" if turn_index < len(ordered_turns) - 1 else "SETTLE_HOLD",
                duration_kind="SUSTAINED",
                authority_source_type="DialogueTurn",
                authority_source_key=f"turn_{turn.order}_listener_behavior",
                involved_character_keys=other_characters or all_character_keys,
                feasibility_window_sec=(cursor, reaction_end),
                description=reaction_text,
            )
        )
        cursor = reaction_end

    beats.append(
        TemporalBeat(
            beat_id="ending_state",
            order=max([beat.order for beat in beats], default=0) + 100,
            kind="ENDING_STATE",
            duration_kind="ENDING",
            authority_source_type=(
                "ClipSpec.planned_ending_state"
                if spec.planned_ending_state is not None
                else "ClipSpec.ending_state"
            ),
            authority_source_key="ending_state",
            involved_character_keys=all_character_keys,
            feasibility_window_sec=(cursor, max(cursor, effective_new_footage_sec)),
            description=spec.ending_state,
        )
    )

    if current_environment is not None:
        scene_transition_mode = resolve_scene_transition_mode(
            current_environment, previous_ending_environment, shot_cut_requested=shot_cut_requested
        )
    else:
        scene_transition_mode = (
            SceneTransitionMode.SAME_SCENE_NEW_SHOT
            if shot_cut_requested
            else SceneTransitionMode.SAME_SCENE_CONTINUATION
        )
    plan = TemporalPerformancePlan(
        target_duration_sec=effective_new_footage_sec,
        beats=tuple(sorted(beats, key=lambda beat: beat.order)),
        scene_transition_mode=scene_transition_mode,
        story_intent=spec.story_intent,
    )
    validate_v3_production_temporal_plan(plan)
    return plan


# ---------------------------------------------------------------------------
# Long-dialogue automatic multi-Clip segmentation ("V3 PRODUCTION ENGINE
# COMPLETENESS CLOSURE" Sec. 5-9).
#
# V3 previously only failed safely (LongDialogueReplanRequired) when a
# single DialogueTurn did not fit one target's speech budget -- it never
# auto-split into a valid multi-Clip sequence. This closes that gap by
# reusing the REAL, already-qualified (Q4 LONG_DIALOGUE_MULTI_CLIP)
# production.speech_contract.plan_speech_beats/TargetPackingPlan authority
# -- never a second, V3-only segmentation system. Each resulting SpeechBeat
# becomes its own full per-target TemporalPerformancePlan via the exact
# same project_temporal_performance_plan_from_clip_spec used for an
# ordinary single-target Clip, so every segment gets real opening/dialogue/
# closure/reaction/ending beats, not a bare text split.
#
# Continuation between the resulting segments is NOT re-resolved here: in
# real production each segment becomes its own Clip row, and the existing
# per-Clip resolve_continuation_source authority (domain/invariants.py --
# already used by every real V1/V2 CONTINUE Clip) supplies segment N+1's
# actual approved-canonical-only opening authority from segment N's real
# canonical Candidate once segment N is rendered and approved. This
# function's job is narrower and zero-GPU: prove each segment's own
# TemporalPerformancePlan is individually correct, that the exact
# authored lexical sequence survives segmentation intact, and that no
# segment's prompt ever contains another segment's dialogue text.
# ---------------------------------------------------------------------------


def _build_clip_spec_for_speech_beat_segment(
    spec: ClipSpec,
    beat: Any,
    *,
    is_final_beat: bool,
    character_key_by_speaker: Mapping[str, str],
) -> ClipSpec:
    """Project one real per-segment ``ClipSpec`` from a ``SpeechBeat`` --
    identical to ``spec`` except its single ``DialogueTurn`` is replaced by
    exactly this beat's own (already sentence-complete, lexically
    unmodified) text, and the ending state is either the real authored
    ending (the final beat) or a purely physical, non-speech-implying
    closure (every earlier beat) -- never a fabricated "continues
    talking"-style phrase (the exact historical Q4 defect class)."""

    original_turn = spec.dialogue_turns[0]
    segment_turn = original_turn.model_copy(
        update={"order": 1, "text": beat.model_facing_text, "utterance_state": "COMPLETE"}
    )
    if is_final_beat:
        ending_state = spec.ending_state
        planned_ending_state = spec.planned_ending_state
    else:
        # Purely physical: no verb implying more speech is coming --
        # avoids reintroducing the leaked "continues explaining..."
        # framing the real Q4 repair (speech_contract.py module note)
        # exists to prevent. Resolved through the same semantic-key
        # mapping every other model-facing beat description uses --
        # never the raw backend speaker_key (that would reintroduce the
        # internal-identifier-leak defect class fixed for V2/V3 already).
        speaker_char = character_key_by_speaker.get(beat.speaker_key, beat.speaker_key)
        ending_state = (
            f"[[{speaker_char}]] finishes this segment and pauses in place, "
            "mouth closed, expression steady."
        )
        planned_ending_state = None
    # Only the opening (first) segment inherits the authored `actions`
    # prose; later segments open from the real authored `continuity`
    # description instead of re-describing the first segment's opening
    # action, since that action is not necessarily still happening.
    actions = spec.actions if beat.beat_index == 1 else spec.continuity
    return spec.model_copy(
        update={
            "dialogue_turns": (segment_turn,),
            "actions": actions,
            "ending_state": ending_state,
            "planned_ending_state": planned_ending_state,
        }
    )


class LongDialogueV3Segment(BaseModel):
    """One resolved segment of a long-dialogue split: the real per-segment
    ``ClipSpec`` (dialogue_turns narrowed to exactly this SpeechBeat's own
    text), its footage budget, and its already-projected
    ``TemporalPerformancePlan`` -- everything a caller needs to run this
    segment through ``compose_v3_execution_prompt`` unchanged, exactly as
    an ordinary single-target Clip would be."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    beat_index: int
    beat_count: int
    clip_spec: Any  # ClipSpec (kept as Any to avoid a runtime import cycle)
    effective_new_footage_sec: float
    temporal_plan: TemporalPerformancePlan


class DialogueArcV3Segment(BaseModel):
    """One already-authorized durable DialogueArc segment projected into
    V3's real per-target authority.

    ``DialogueArcPlan`` remains the sole owner of conversation packing and
    exact turn text.  This object deliberately owns neither a second split
    policy nor a mutable dialogue copy: it makes the Arc's existing segment
    executable by giving that exact segment its own ClipSpec and
    TemporalPerformancePlan.  The persisted continuation state machine still
    decides when the next segment may run (only after the prior Candidate is
    human-approved).
    """

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    segment_index: int
    segment_count: int
    clip_spec: Any  # ClipSpec; kept Any to avoid an import cycle at module load.
    effective_new_footage_sec: float
    temporal_plan: TemporalPerformancePlan


def _build_clip_spec_for_dialogue_arc_v3_segment(
    spec: ClipSpec,
    arc_segment: Any,
    *,
    character_key_by_speaker: Mapping[str, str],
) -> ClipSpec:
    """Project an immutable Arc segment into the ordinary V3 ClipSpec path.

    This is intentionally a projection, not an Arc repair or a planning
    request.  In particular, it never asks an LLM to make a later segment
    sound different, and it never carries a full-arc ending into an
    intermediate target.
    """
    from h3_studio.production.speaker_binding import DialogueTurn
    from h3_studio.production.speech_contract import project_silent_audio

    turns = tuple(
        DialogueTurn(
            order=index,
            speaker_key=turn.speaker_key,
            text=turn.text,
            speech_rate=turn.speech_rate,
            subtext=turn.subtext,
            performance_intent=turn.performance_intent,
            listener_behavior=turn.listener_reaction_expectation,
            relationship_delta_target=arc_segment.relationship_delta_target,
            utterance_state=turn.utterance_state,
            interrupts_turn_order=turn.interrupts_turn_order,
            boundary_hint=turn.boundary_hint,
        )
        for index, turn in enumerate(arc_segment.turns, 1)
    )
    is_final = bool(arc_segment.is_final)
    if turns:
        last_speaker = turns[-1].speaker_key
        speaker_char = character_key_by_speaker.get(last_speaker, last_speaker)
        intermediate_ending = (
            f"[[{speaker_char}]] finishes this segment and pauses in place, "
            "mouth closed, expression steady."
        )
        return spec.model_copy(
            update={
                "purpose": arc_segment.micro_objective or spec.purpose,
                "story_intent": arc_segment.micro_objective or spec.story_intent,
                "camera": arc_segment.camera_intent or spec.camera,
                "actions": (
                    spec.actions
                    if arc_segment.segment_index == 1
                    else (arc_segment.performance_intent or spec.continuity)
                ),
                "dialogue_turns": turns,
                "first_speaker": turns[0].speaker_key,
                "last_speaker": last_speaker,
                "silent_head_seconds": 0.0,
                "silent_tail_seconds": 0.70 if not is_final else spec.silent_tail_seconds,
                "ending_state": spec.ending_state if is_final else intermediate_ending,
                "planned_ending_state": spec.planned_ending_state if is_final else None,
            }
        )

    # Full silent Arc beats are already a real durable Arc capability.  They
    # must become true V3 NO_DIALOGUE targets rather than inherit an earlier
    # speaking segment's audio prose/voice authority.
    if not arc_segment.is_silent:
        raise ValueError("DIALOGUE_ARC_SEGMENT_WITHOUT_TURNS_MUST_BE_SILENT")
    return spec.model_copy(
        update={
            "purpose": arc_segment.micro_objective or spec.purpose,
            "story_intent": arc_segment.micro_objective or spec.story_intent,
            "camera": arc_segment.camera_intent or spec.camera,
            "actions": arc_segment.performance_intent or spec.actions,
            "audio": project_silent_audio(spec.audio),
            "dialogue_turns": (),
            "first_speaker": None,
            "last_speaker": None,
            "silent_head_seconds": 0.0,
            "silent_tail_seconds": spec.silent_tail_seconds,
            "ending_state": spec.ending_state if is_final else spec.continuity,
            "planned_ending_state": spec.planned_ending_state if is_final else None,
        }
    )


def plan_dialogue_arc_v3_segments(
    spec: ClipSpec,
    *,
    arc_plan: Any,
    segment_effective_footage_sec: tuple[float, ...],
    character_key_by_speaker: Mapping[str, str],
    language: str = "English",
) -> tuple[DialogueArcV3Segment, ...]:
    """Project a durable multi-speaker Arc through the V3 timeline path.

    The existing ``DialogueArcPlan`` / ``plan_dialogue_arc_segments`` code
    remains the one packing authority.  This function only verifies its
    structure and makes every already-packed segment individually legal for
    V3 composition.  Supplying fewer target budgets than durable segments is
    a hard error: silently reusing a budget would make a later segment's
    feasibility unproven.
    """
    from h3_studio.production.dialogue_arc import (
        DialogueArcPlan,
        validate_dialogue_arc_structure,
    )

    resolved_arc = (
        arc_plan if isinstance(arc_plan, DialogueArcPlan) else DialogueArcPlan.model_validate(arc_plan)
    )
    errors = validate_dialogue_arc_structure(resolved_arc)
    if errors:
        raise ValueError("DIALOGUE_ARC_STRUCTURALLY_INVALID: " + "; ".join(errors))
    if len(segment_effective_footage_sec) < resolved_arc.segment_count:
        raise ValueError(
            "plan_dialogue_arc_v3_segments requires one effective footage budget "
            "for every durable DialogueArc segment"
        )

    projected: list[DialogueArcV3Segment] = []
    for arc_segment in resolved_arc.segments:
        footage = float(segment_effective_footage_sec[arc_segment.segment_index - 1])
        if footage <= 0:
            raise ValueError("DIALOGUE_ARC_SEGMENT_EFFECTIVE_FOOTAGE_INVALID")
        segment_spec = _build_clip_spec_for_dialogue_arc_v3_segment(
            spec, arc_segment, character_key_by_speaker=character_key_by_speaker
        )
        if arc_segment.is_silent:
            temporal_plan = project_temporal_performance_plan_for_silent_clip_spec(
                segment_spec,
                effective_new_footage_sec=footage,
                character_keys=tuple(dict.fromkeys(character_key_by_speaker.values())),
            )
        else:
            temporal_plan = project_temporal_performance_plan_from_clip_spec(
                segment_spec,
                effective_new_footage_sec=footage,
                character_key_by_speaker=character_key_by_speaker,
                language=language,
            )
        projected.append(
            DialogueArcV3Segment(
                segment_index=arc_segment.segment_index,
                segment_count=arc_segment.segment_count,
                clip_spec=segment_spec,
                effective_new_footage_sec=footage,
                temporal_plan=temporal_plan,
            )
        )
    return tuple(projected)


def plan_long_dialogue_v3_segments(
    spec: ClipSpec,
    *,
    segment_effective_footage_sec: tuple[float, ...],
    character_key_by_speaker: Mapping[str, str],
    language: str = "English",
) -> tuple[LongDialogueV3Segment, ...]:
    """Split one over-budget ``DialogueTurn`` into an ordered sequence of
    real, individually-complete ``LongDialogueV3Segment``s, reusing
    ``production.speech_contract.plan_speech_beats`` (the real,
    already-qualified Q4 long-dialogue authority) -- never a second
    segmentation system. Raises ``LongDialogueReplanRequired`` (the same
    real signal ``plan_speech_beats``/the single-target projector already
    raise) if the dialogue cannot be safely segmented within the supplied
    per-target footage budgets.

    Callers must supply at least 2 footage budgets (a dialogue that fits
    one target should go through
    ``project_temporal_performance_plan_from_clip_spec`` directly, not
    this function).
    """
    from h3_studio.production.speech_contract import (
        LongDialogueReplanRequired,
        plan_speech_beats,
        reconstruct_speech_beats_lexical_sequence,
    )

    if len(spec.dialogue_turns) != 1:
        raise ValueError(
            "plan_long_dialogue_v3_segments requires exactly one DialogueTurn "
            "(matches plan_speech_beats' own real precondition -- multi-speaker "
            "long-dialogue packing is a separate, not-yet-implemented shape)"
        )
    if len(segment_effective_footage_sec) < 2:
        raise ValueError(
            "plan_long_dialogue_v3_segments requires at least 2 target footage "
            "budgets; a dialogue that fits one target should use "
            "project_temporal_performance_plan_from_clip_spec directly"
        )

    beats = plan_speech_beats(
        spec, segment_effective_footage_sec=segment_effective_footage_sec, language=language
    )

    # Hard lexical-integrity proof -- SOURCE_DIALOGUE_LEXICAL_SEQUENCE ==
    # CONCATENATED_SPEECH_BEAT_LEXICAL_SEQUENCE, never satisfied via ASR
    # fuzzy matching (plan_speech_beats' own established invariant).
    source_words = tuple(re.findall(r"[\w'-]+", spec.dialogue_turns[0].text.casefold()))
    reconstructed_words = reconstruct_speech_beats_lexical_sequence(beats)
    if source_words != reconstructed_words:
        raise LongDialogueReplanRequired(
            "SEGMENTED_LEXICAL_SEQUENCE_MISMATCH", unsafe_text=spec.dialogue_turns[0].text
        )

    # plan_speech_beats may legitimately produce more beats than footage
    # budgets supplied (any beat beyond the given budgets reuses the LAST
    # supplied budget -- mirrors plan_speech_beats' own
    # _max_words_for_segment_index policy exactly, so a trailing beat is
    # never silently dropped by truncating a plain zip()).
    segments: list[LongDialogueV3Segment] = []
    for index, beat in enumerate(beats):
        footage = (
            segment_effective_footage_sec[index]
            if index < len(segment_effective_footage_sec)
            else segment_effective_footage_sec[-1]
        )
        segment_spec = _build_clip_spec_for_speech_beat_segment(
            spec,
            beat,
            is_final_beat=beat.beat_index == beat.beat_count,
            character_key_by_speaker=character_key_by_speaker,
        )
        plan = project_temporal_performance_plan_from_clip_spec(
            segment_spec,
            effective_new_footage_sec=footage,
            character_key_by_speaker=character_key_by_speaker,
            language=language,
        )
        segments.append(
            LongDialogueV3Segment(
                beat_index=beat.beat_index,
                beat_count=beat.beat_count,
                clip_spec=segment_spec,
                effective_new_footage_sec=footage,
                temporal_plan=plan,
            )
        )
    return tuple(segments)


def project_temporal_performance_plan_for_silent_clip_spec(
    spec: ClipSpec,
    *,
    effective_new_footage_sec: float,
    character_keys: tuple[str, ...] = (),
    scene_transition_mode: SceneTransitionMode | None = None,
    current_environment: Any | None = None,
    previous_ending_environment: Any | None = None,
    shot_cut_requested: bool = False,
    visual_reference_authority: Mapping[str, int] | None = None,
) -> TemporalPerformancePlan:
    """Zero-vocal WHAT/WHEN authority for a true NO_DIALOGUE Clip (plan
    directive "V3 PRODUCTION ENGINE COMPLETENESS CLOSURE" Sec. 2-4).

    Mirrors ``h3_execution_prompt.resolve_execution_intent``'s own mode
    computation (``mode = "SPEECH" if ordered or spec.intentional_vocal_events
    else "SILENT"``) -- this projector is only valid for the true-silent
    case: zero ``dialogue_turns`` AND zero ``intentional_vocal_events``. A
    Clip with nonverbal vocal events but no lexical dialogue is a
    different, not-yet-supported V3 shape (still routed through
    ``project_h3_execution_prompt`` today) -- raising here rather than
    silently mishandling it.

    Beat shape: one SUSTAINED ``OPENING_STATE`` beat (from ``spec.actions``)
    covering the silent head; followed by any authored ``spatial_beats``
    (PHYSICAL_ACTION) or fallback SUSTAINED ``PHYSICAL_ACTION`` beat (from
    ``spec.continuity``); one ENDING ``ENDING_STATE`` beat (from
    ``spec.planned_ending_state`` if present, else ``spec.ending_state``)
    covering the silent tail. All spatial beats and ending states are strictly
    ordered with ENDING_STATE guaranteed to be final.
    """
    if spec.dialogue_turns or spec.intentional_vocal_events:
        raise ValueError(
            "project_temporal_performance_plan_for_silent_clip_spec requires zero "
            "dialogue_turns AND zero intentional_vocal_events (a Clip with nonverbal "
            "vocal events but no lexical dialogue is a different, not-yet-supported "
            "V3 shape; a Clip with dialogue_turns uses the SPEECH-mode projector)"
        )

    if not character_keys:
        character_keys = tuple(
            dict.fromkeys(
                [f"CHARACTER_{b.subject_index}" for b in sorted(spec.bindings, key=lambda b: b.subject_index)]
                + [spatial.character_key for spatial in spec.spatial_beats]
            )
        )

    head_sec = max(float(spec.silent_head_seconds), 0.3)
    tail_sec = max(float(spec.silent_tail_seconds), 0.3)
    action_end = max(head_sec, effective_new_footage_sec - tail_sec)

    visual_subjects, conflicts = _resolve_visual_subjects_and_conflicts(
        spec, None, visual_reference_authority
    )

    beats: list[TemporalBeat] = [
        TemporalBeat(
            beat_id="opening_state",
            order=1,
            kind="OPENING_STATE",
            duration_kind="SUSTAINED",
            authority_source_type="ClipSpec",
            authority_source_key="actions",
            involved_character_keys=character_keys,
            feasibility_window_sec=(0.0, head_sec),
            description=spec.actions,
            spatial_blocking=tuple(spec.spatial_blocking),
        )
    ]

    sorted_spatial = sorted(spec.spatial_beats, key=lambda s: s.timeline_order)
    n_spatial = len(sorted_spatial)
    spatial_orders: set[int] = set()
    for i, spatial in enumerate(sorted_spatial):
        expected_subject_index = _lookup_subject_for_character(
            spatial.character_key, visual_subjects, conflicts, spec
        )
        if spatial.blocking.subject_index != expected_subject_index:
            raise ValueError("SPATIAL_CHARACTER_SUBJECT_MISMATCH")
        if spatial.timeline_order in spatial_orders or spatial.timeline_order == 1:
            raise ValueError("GLOBAL_TEMPORAL_ORDER_DUPLICATE")
        spatial_orders.add(spatial.timeline_order)
        w_start = head_sec + i * ((action_end - head_sec) / n_spatial)
        w_end = head_sec + (i + 1) * ((action_end - head_sec) / n_spatial)
        beats.append(
            TemporalBeat(
                beat_id=spatial.beat_id,
                order=spatial.timeline_order,
                kind="PHYSICAL_ACTION",
                duration_kind="TRANSITION",
                authority_source_type="SpatialBeatIntent",
                authority_source_key=spatial.beat_id,
                involved_character_keys=(spatial.character_key,),
                feasibility_window_sec=(round(w_start, 3), round(w_end, 3)),
                description=(
                    spatial.blocking.motion_action
                    or spatial.blocking.entry_exit_state
                    or f"[[{spatial.character_key}]] holds the authored blocking."
                ),
                spatial_blocking=(spatial.blocking,),
                spatial_owner_keys=(spatial.character_key,),
            )
        )

    if not spec.spatial_beats and spec.continuity:
        beats.append(
            TemporalBeat(
                beat_id="physical_action",
                order=2,
                kind="PHYSICAL_ACTION",
                duration_kind="SUSTAINED",
                authority_source_type="ClipSpec",
                authority_source_key="continuity",
                involved_character_keys=character_keys,
                feasibility_window_sec=(head_sec, action_end),
                description=spec.continuity,
            )
        )

    ending_order = max([b.order for b in beats], default=1) + 100
    beats.append(
        TemporalBeat(
            beat_id="ending_state",
            order=ending_order,
            kind="ENDING_STATE",
            duration_kind="ENDING",
            authority_source_type=(
                "ClipSpec.planned_ending_state"
                if spec.planned_ending_state is not None
                else "ClipSpec.ending_state"
            ),
            authority_source_key="ending_state",
            involved_character_keys=character_keys,
            feasibility_window_sec=(action_end, effective_new_footage_sec),
            description=spec.ending_state,
        )
    )

    if scene_transition_mode is None:
        if current_environment is not None:
            scene_transition_mode = resolve_scene_transition_mode(
                current_environment, previous_ending_environment, shot_cut_requested=shot_cut_requested
            )
        else:
            scene_transition_mode = (
                SceneTransitionMode.SAME_SCENE_NEW_SHOT
                if shot_cut_requested
                else SceneTransitionMode.SAME_SCENE_CONTINUATION
            )

    plan = TemporalPerformancePlan(
        target_duration_sec=effective_new_footage_sec,
        beats=tuple(sorted(beats, key=lambda beat: beat.order)),
        scene_transition_mode=scene_transition_mode,
        story_intent=spec.story_intent or "",
    )
    validate_v3_production_temporal_plan(plan)
    return plan


class V3FrozenComposition(BaseModel):
    """Everything a server-owned storage location (``execution_snapshot_json``
    -- see ``verify_v3_prompt_origin``'s docstring for the trust-anchor
    design) must persist to let T2-H0A later re-finalize deterministically
    without re-invoking the Composer, and to let same-semantic reroll reuse
    the frozen composition without a new Composer call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt_profile: Literal["h3-timeline-first-hybrid-ref2va-v3"] = (
        "h3-timeline-first-hybrid-ref2va-v3"
    )
    temporal_plan_canonical_sha256: str
    composition_packet_canonical_sha256: str
    composer_policy_sha256: str
    frozen_packet: PromptCompositionPacket
    frozen_draft: PromptDraft
    subject_definitions_text: str
    retention_analysis_text: str
    character_placeholder_values: dict[str, str]
    dialogue_placeholder_values: dict[str, str]
    # Exact lexical dialogue remains deliberately hidden from the Composer,
    # but its server-derived identity must still participate in frozen
    # authority verification.  A default preserves model parsing of older
    # snapshots; the production contract treats an empty legacy value as
    # non-reusable rather than silently trusting it.
    dialogue_authority_sha256: str = ""
    final_prompt_sha256: str
    first_composition_pass: bool
    composition_attempt_count: int


class V3ExecutionPromptResult(BaseModel):
    """V3's real-path counterpart to
    ``h3_execution_prompt.H3ExecutionPromptResult`` -- the shape a real
    Candidate-generation request actually consumes/persists."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt_profile: Literal["h3-timeline-first-hybrid-ref2va-v3"] = (
        "h3-timeline-first-hybrid-ref2va-v3"
    )
    text: str
    sha256: str
    frozen: V3FrozenComposition


async def compose_v3_execution_prompt(
    spec: ClipSpec,
    *,
    composer: PromptComposer,
    composer_policy_text: str,
    effective_new_footage_sec: float,
    character_key_by_speaker: Mapping[str, str] | None = None,
    speaker_audio_tags: Mapping[str, str] | None = None,
    task_role: Literal["START", "CONTINUE"] = "START",
    language: str = "English",
    scene_transition_mode: SceneTransitionMode | None = None,
    visual_reference_authority: Mapping[str, int] | None = None,
) -> V3ExecutionPromptResult:
    """The real end-to-end V3 pipeline a Candidate-generation request calls
    in place of ``project_h3_execution_prompt`` when
    ``prompt_profile == H3_TIMELINE_FIRST_HYBRID_REF2VA_V3``.

    Composition (the Composer call, via ``compose_prompt_draft``) is
    stochastic and happens exactly ONCE here, INSIDE this trusted
    server-side call -- never re-invoked by later verification (see
    ``verify_v3_prompt_origin``). Coverage is checked BEFORE the Composer
    is ever called: ``TemporalPerformanceReplanRequired`` propagates to
    the caller with the Composer never invoked, so a spy/mock on
    ``composer.compose`` asserting zero calls is a real, meaningful
    regression for the insufficient-coverage case.
    """
    from h3_studio.planning.h3_execution_prompt import (
        _clean_model_facing_text,
        _present_bindings,
        _subject_definitions,
        build_h3_speaker_token_map,
    )
    from h3_studio.production.director import director_prose_v2

    # Spatial-blocking wiring (plan directive Sec. 15-16): reuse the exact
    # same resolution V1/V2 already use in resolve_execution_intent --
    # director_prose_v2(spec.shot_intent, blocking=spec.spatial_blocking,
    # scene_plan=spec.scene_director_plan), falling back to the raw
    # spec.camera free-text field only when no typed ShotIntent is
    # authored. director_prose_v2's blocking clause already resolves
    # position from typed SpatialBlockingIntent.subject_index (a stable
    # reference selector, never identity) -- e.g. "Subject 2: right,
    # facing the harbor" -- so screen position is real per-Shot SCENE
    # STATE described in prose, while every downstream identity
    # resolution (speaker/Sx/Audio/mouth binding) stays keyed off the
    # Character, never off which side of the frame that text mentions.
    # This is a read of existing typed authority only -- never a second,
    # V3-only spatial-position system.
    director_line = (
        director_prose_v2(
            spec.shot_intent,
            blocking=spec.spatial_blocking,
            scene_plan=spec.scene_director_plan,
        )
        if spec.shot_intent is not None
        else ""
    )
    if director_line:
        director_line = _clean_model_facing_text(director_line)
    resolved_camera_intent = director_line if director_line else spec.camera

    visual_subjects, conflicts = _resolve_visual_subjects_and_conflicts(
        spec, character_key_by_speaker, visual_reference_authority
    )
    canonical_char_keys: list[str] = []
    if character_key_by_speaker:
        canonical_char_keys.extend(character_key_by_speaker.values())
    for b in sorted(spec.bindings, key=lambda b: b.subject_index):
        canonical_char_keys.append(f"CHARACTER_{b.subject_index}")
    for spatial in spec.spatial_beats:
        if _PLACEHOLDER_KEY_RE.match(spatial.character_key):
            canonical_char_keys.append(spatial.character_key)
    resolved_character_keys = tuple(dict.fromkeys(canonical_char_keys))

    is_silent = not spec.dialogue_turns and not spec.intentional_vocal_events
    audio_tags = dict(speaker_audio_tags or {})
    if is_silent:
        if audio_tags:
            # V3_SILENT_CLIP_UNEXPECTED_VOICE_REFERENCE (plan directive Sec. 4,
            # case D): a true NO_DIALOGUE Clip (zero dialogue_turns, zero
            # intentional_vocal_events) must carry zero Character voice Audio
            # references -- fail BEFORE the Composer/H3 are ever reached,
            # never silently drop the tag or silently proceed.
            raise ValueError(
                "V3_SILENT_CLIP_UNEXPECTED_VOICE_REFERENCE: a NO_DIALOGUE ClipSpec "
                "(zero dialogue_turns, zero intentional_vocal_events) must not carry "
                "any speaker_audio_tags"
            )
        plan = project_temporal_performance_plan_for_silent_clip_spec(
            spec,
            effective_new_footage_sec=effective_new_footage_sec,
            character_keys=resolved_character_keys,
            visual_reference_authority=visual_reference_authority,
        )
    else:
        plan = project_temporal_performance_plan_from_clip_spec(
            spec,
            effective_new_footage_sec=effective_new_footage_sec,
            character_key_by_speaker=character_key_by_speaker or {},
            language=language,
            visual_reference_authority=visual_reference_authority,
        )
    if scene_transition_mode is not None:
        # The StoryPacket-derived projection is the sole transition owner.
        # This prevents a later workflow or prose layer from overriding it.
        plan = plan.model_copy(update={"scene_transition_mode": scene_transition_mode})
    coverage = evaluate_temporal_event_coverage(plan)
    if not coverage.covered:
        raise TemporalPerformanceReplanRequired(coverage)
    validate_v3_production_temporal_plan(plan)

    has_audio_reference = bool(audio_tags)
    emotion_intent = _clean_model_facing_text(spec.story_intent) if spec.story_intent else ""
    packet = project_composition_packet_from_temporal_plan(
        plan,
        task_role=task_role,
        has_audio_reference=has_audio_reference,
        style=spec.style,
        location_environment=spec.continuity,
        continuity_intent=spec.continuity,
        camera_intent=resolved_camera_intent,
        shot_intent=spec.shot_intent,
        emotion_intent=emotion_intent,
        character_keys=resolved_character_keys,
        soundscape_intent=spec.audio,
        music_intent=spec.music_intent or "N/A",
        ending_state_intent=spec.ending_state,
        dialogue_language=language,
    )

    outcome = await compose_prompt_draft(packet, composer)
    if outcome.failed or outcome.draft is None:
        raise DraftValidationError(
            tuple(err for attempt in outcome.attempts for err in attempt.errors)
            or ("PROMPT_COMPOSITION_FAILED",)
        )
    draft = outcome.draft

    ordered_turns = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
    active = {turn.speaker_key for turn in ordered_turns}
    speaker_tokens = build_h3_speaker_token_map(spec)
    subject_definitions_text = _subject_definitions(
        spec, active=active, audio_tags=audio_tags, speaker_tokens=speaker_tokens
    )
    audio_retention_lines = "\n".join(
        f"{audio_tags[speaker_key]}: reference - guides the voice timbre and delivery of "
        f"<Subject {next(b.subject_index for b in spec.bindings if b.speaker_key == speaker_key)}> "
        f"without copying the original signal."
        for speaker_key in dict.fromkeys(turn.speaker_key for turn in ordered_turns)
        if audio_tags.get(speaker_key)
    )
    # V3-local continuity line (plan directive Sec. 16): deliberately does
    # NOT reuse h3_execution_prompt._continuity_retention_line, whose
    # "Additional authored continuity: ..." label is internal-planning
    # vocabulary that must never reach V3's model-facing output -- V1/V2
    # keep using that shared function completely unchanged. Same
    # underlying fact (environment/clothing/props/continuity), phrased in
    # the same "<owner>: fully_preserved - <description>" style already
    # used by the per-Subject identity-lock lines above, not a meta label.
    retention_analysis_text = (
        "\n".join(
            f"<Subject {binding.subject_index}>: fully_preserved - preserve the locked identity and "
            f"physical mouth of the subject."
            for binding in _present_bindings(spec)
        )
        + (f"\n{audio_retention_lines}" if audio_retention_lines else "")
        + f"\nEnvironment: fully_preserved - {spec.continuity}"
    )

    character_placeholder_values = {}
    for key in resolved_character_keys:
        try:
            subj = _lookup_subject_for_character(key, visual_subjects, conflicts, spec)
            character_placeholder_values[key] = f"<Subject {subj}>"
        except Exception:
            continue
    # Natural Ref2VA speaking-event prose (plan directive Sec. 7-8), not a
    # token pile: the voice-reference relationship ("speaking with the
    # voice timbre referenced from <Audio N>") is established naturally on
    # a Character's FIRST vocal event in this target; a RETURNING speaker's
    # later turn reuses "<Subject N> (Sx)" alone, since the relationship is
    # already established and repeating it every turn is exactly the kind
    # of backend-control-plane-adjacent verbosity (and speech priming) this
    # architecture is meant to avoid.
    established_speakers: set[str] = set()
    dialogue_placeholder_values: dict[str, str] = {}
    for turn in ordered_turns:
        speaker = next(b for b in spec.bindings if b.speaker_key == turn.speaker_key)
        token = speaker_tokens[turn.speaker_key]
        tag = audio_tags.get(turn.speaker_key, "")
        subject_ref = f"<Subject {speaker.subject_index}> {token}".replace("  ", " ").strip()
        speech_rate = getattr(turn, "speech_rate", None)
        delivery_intent = getattr(turn, "delivery_intent", None)
        if speech_rate is not None:
            rate_clause = speech_rate_prose(speech_rate)
        elif delivery_intent is not None:
            rate_clause = delivery_intent_prose(delivery_intent)
        else:
            rate_clause = ""
        if tag and turn.speaker_key not in established_speakers:
            speaking_clause = (
                f"{subject_ref}, {rate_clause}, with the voice timbre referenced from {tag}, says,"
                if rate_clause
                else f"{subject_ref}, speaking with the voice timbre referenced from {tag}, says,"
            )
        else:
            speaking_clause = (
                f"{subject_ref}, {rate_clause}, says,"
                if rate_clause
                else f"{subject_ref} says,"
            )
        established_speakers.add(turn.speaker_key)
        dialogue_placeholder_values[f"DIALOGUE_EVENT_{turn.order}"] = (
            f"{speaking_clause} <d>[{turn.language}] {turn.text}</d>"
        )

    final_text = finalize_prompt_draft(
        draft,
        subject_definitions_text=subject_definitions_text,
        retention_analysis_text=retention_analysis_text,
        character_placeholder_values=character_placeholder_values,
        dialogue_placeholder_values=dialogue_placeholder_values,
        packet=packet,
    )
    final_gate_errors = evaluate_v3_final_prompt_gates(
        final_text, expected_shot_count=plan.shot_count()
    )
    if final_gate_errors:
        # Fail-closed defense-in-depth: the RAW DRAFT gates should have
        # already rejected anything that could produce this, so reaching
        # here indicates a real gap in those gates -- surface it loudly
        # rather than submitting a defective prompt.
        raise PromptFinalizationError("FINAL_PROMPT_GATE_FAILED:" + ",".join(final_gate_errors))
    final_sha256 = hashlib.sha256(final_text.encode("utf-8")).hexdigest()
    policy_sha256 = hashlib.sha256(composer_policy_text.encode("utf-8")).hexdigest()

    dialogue_authority_sha256 = hashlib.sha256(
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
                for turn in ordered_turns
            ],
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    frozen = V3FrozenComposition(
        temporal_plan_canonical_sha256=plan.canonical_sha256(),
        composition_packet_canonical_sha256=packet.canonical_sha256(),
        composer_policy_sha256=policy_sha256,
        frozen_packet=packet,
        frozen_draft=draft,
        subject_definitions_text=subject_definitions_text,
        retention_analysis_text=retention_analysis_text,
        character_placeholder_values=character_placeholder_values,
        dialogue_placeholder_values=dialogue_placeholder_values,
        dialogue_authority_sha256=dialogue_authority_sha256,
        final_prompt_sha256=final_sha256,
        first_composition_pass=outcome.first_composition_pass,
        composition_attempt_count=len(outcome.attempts),
    )
    return V3ExecutionPromptResult(text=final_text, sha256=final_sha256, frozen=frozen)


# --------------------------------------------------------------------------
# Adapter: V3ExecutionPromptResult -> h3_execution_prompt.H3ExecutionPromptResult.
#
# Downstream consumers (validate_execution_prompt_temporal_leak,
# evaluate_h3_prompt_semantic_coverage, PromptMaster.validate_dialogue_parity,
# and others in the real candidate_adapter.py/contract.py request path) are
# all written against the exact H3ExecutionPromptResult shape (extra="forbid",
# required mode/sections/active_speakers/active_audio_slots/
# dialogue_occurrences/dialogue_sha256). This adapter is the ONLY place V3
# constructs that shape -- it deliberately REUSES the real compiler's own
# derivation logic for the two integrity-sensitive fields
# (``dialogue_occurrences`` via ``validate_dialogue_occurrences``,
# ``dialogue_sha256`` via the identical sha256("\n".join(turn.text...))
# construction V1/V2 use) rather than recomputing them independently -- a
# faithful adapter must fail the exact same way the real compiler would on a
# corrupted/duplicated dialogue block, not merely produce a same-shaped
# object.
# --------------------------------------------------------------------------


def adapt_v3_result_to_h3_execution_prompt_result(
    spec: ClipSpec, v3_result: V3ExecutionPromptResult
) -> H3ExecutionPromptResult:
    """Build a real ``h3_execution_prompt.H3ExecutionPromptResult`` from a
    V3 pipeline result, so every existing downstream consumer of that type
    (temporal-leak validation, semantic-coverage evaluation, PromptMaster
    dialogue-parity checks, etc.) works unmodified for V3 Candidates. The
    return type is only a TYPE_CHECKING import (no runtime import cycle --
    ``h3_execution_prompt`` does not import this module); the real class is
    imported at runtime inside this function body, same as its other
    lazy-import call sites in this module."""
    from h3_studio.planning.h3_execution_prompt import (
        H3ExecutionPromptResult,
        validate_dialogue_occurrences,
    )

    frozen = v3_result.frozen
    sections = _finalize_prompt_draft_sections(
        frozen.frozen_draft,
        subject_definitions_text=frozen.subject_definitions_text,
        retention_analysis_text=frozen.retention_analysis_text,
        character_placeholder_values=frozen.character_placeholder_values,
        dialogue_placeholder_values=frozen.dialogue_placeholder_values,
        packet=frozen.frozen_packet,
    )
    section_map = dict(item.split(":\n", 1) for item in sections)

    # Reuse the real compiler's own dialogue-integrity check -- this raises
    # H3PromptCompilationError on the exact same corruption/duplication
    # shapes (DIALOGUE_DUPLICATED_IN_EXECUTION_PROMPT,
    # DIALOGUE_BLOCK_COUNT_MISMATCH) it would raise for a V1/V2 prompt, so a
    # V3 finalization bug fails closed the same way, not silently.
    occurrences = validate_dialogue_occurrences(v3_result.text, spec)

    ordered_turns = tuple(sorted(spec.dialogue_turns, key=lambda item: item.order))
    active = {turn.speaker_key for turn in ordered_turns}
    dialogue_bytes = "\n".join(turn.text for turn in ordered_turns).encode("utf-8")
    active_slots = tuple(
        binding.audio_slot_index for binding in spec.bindings if binding.speaker_key in active
    )

    return H3ExecutionPromptResult(
        prompt_profile=v3_result.prompt_profile,
        text=v3_result.text,
        sha256=v3_result.sha256,
        # Mirrors h3_execution_prompt.resolve_execution_intent's own mode
        # computation -- a true NO_DIALOGUE Clip (zero dialogue_turns, zero
        # intentional_vocal_events) is SILENT; everything V3 currently
        # supports otherwise is SPEECH.
        mode="SILENT" if not ordered_turns and not spec.intentional_vocal_events else "SPEECH",
        sections=section_map,
        active_speakers=tuple(dict.fromkeys(turn.speaker_key for turn in ordered_turns)),
        active_audio_slots=active_slots,
        dialogue_occurrences=occurrences,
        dialogue_sha256=hashlib.sha256(dialogue_bytes).hexdigest(),
    )


__all__ = [
    "H3_TIMELINE_FIRST_HYBRID_REF2VA_V3",
    "ActionBeatMeta",
    "BeatSegment",
    "CompositionAttemptResult",
    "CompositionOutcome",
    "DialogueEventMeta",
    "DraftValidationError",
    "FakePromptComposer",
    "GlobalTemporalOrder",
    "PromptComposer",
    "PromptCompositionPacket",
    "PromptDraft",
    "PromptFinalizationError",
    "ReactionBeatMeta",
    "TemporalBeat",
    "TemporalCoverageResult",
    "TemporalPerformancePlan",
    "TemporalPerformanceReplanRequired",
    "V3ExecutionPromptResult",
    "V3FrozenComposition",
    "V3OriginVerificationResult",
    "adapt_v3_result_to_h3_execution_prompt_result",
    "compose_prompt_draft",
    "compose_v3_execution_prompt",
    "default_fake_draft",
    "evaluate_temporal_event_coverage",
    "evaluate_v3_final_prompt_gates",
    "finalize_prompt_draft",
    "project_composition_packet_from_temporal_plan",
    "project_temporal_performance_plan_for_silent_clip_spec",
    "project_temporal_performance_plan_from_clip_spec",
    "validate_prompt_draft",
    "validate_v3_dimension_coverage",
    "validate_v3_production_temporal_plan",
    "verify_v3_prompt_origin",
]
